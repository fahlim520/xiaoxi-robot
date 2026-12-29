"""python -B -m unittest test_fah_games 只使用本地测试替身，不接触真实舵机。"""
import json
import math
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import patch

import fah_game as game
import fah_camera
from fah_moves import (ARM_TASKS, GAITS, HEAD_TASKS, HOME, POSES, PRAISE, ROUNDS, HeadTracker,
                       StepDetector, arm_targets, head_targets, load_gaits, make_quiz,
                       praise_for_round, score_pose)
from fah_pose import Body, PoseStream, extract, face_angles
from fah_robot import RobotConnectionError, TonyPiRPC


@unittest.skipUnless(fah_camera.HAS_CV2, "需要 OpenCV")
class CameraRecoveryTest(unittest.TestCase):
    def test_black_placeholder_or_failed_reads_reopen_then_publish_fresh_frame(self):
        import numpy as np
        for blank in (True,False):
            with self.subTest(blank=blank):
                cam=fah_camera.CameraSource.__new__(fah_camera.CameraSource)
                cam._lock=threading.Lock()
                cam._jpeg=b"old"
                cam._stop=False
                cam.error=""
                clock=[100.]
                black=np.zeros((480,640,3),dtype=np.uint8)
                closed=[]
                def bad_frame():
                    clock[0]+=1
                    return (True,black) if blank else (False,None)
                cam.cap=SimpleNamespace(read=bad_frame,release=lambda:closed.append(clock[0]))
                def recovered():
                    cam._stop=True
                    return True,black+90
                def reopen():
                    self.assertIsNone(cam._jpeg)
                    self.assertIn("纯黑" if blank else "没有画面",cam.error)
                    cam.cap=SimpleNamespace(read=recovered)
                    return True
                cam._open=reopen
                with patch("fah_camera.time.monotonic",lambda:clock[0]),patch("fah_camera.time.sleep"):
                    cam._camera_loop()
                    self.assertTrue(cam.latest_jpeg().startswith(b"\xff\xd8"))
                self.assertEqual(closed,[103.])
                self.assertEqual(cam.error,"")


class RulesTest(unittest.TestCase):
    def test_mirror_direction_limits_and_neutral(self):
        self.assertEqual(arm_targets(HOME), {6:575,7:800,8:725,14:425,15:200,16:275})
        self.assertEqual(arm_targets([155,85,0,0])[8],725)
        self.assertGreater(arm_targets([155,0,0,0])[15],650)
        self.assertLess(arm_targets([0,0,155,0])[7],350)
        self.assertEqual(arm_targets([177,190,270,200]), {6:765,7:220,8:725,14:235,15:780,16:275})
        self.assertEqual(head_targets([0,0,0,0,4,4]), {2:1786,1:1312})
        self.assertEqual(head_targets([0,0,0,0,-4,-4]), {2:1214,1:1688})
        self.assertEqual(head_targets(HOME), {2:1500,1:1500})
        self.assertEqual(head_targets([0,0,0,0,.5,.5]), {2:1643,1:1406})
        with patch("fah_config.HEAD_PWM_PAN_RANGE",(1350,1650)):
            self.assertEqual(head_targets(POSES["look_left"][1])[2],1350)

    def test_landmark_mirror_and_missing_wrist(self):
        def pt(x,y):
            return SimpleNamespace(x=x,y=y,z=0,visibility=1,presence=1)
        marks = [pt(.5,.5) for _ in range(33)]
        marks[11:17] = [pt(.6,.4),pt(.4,.4),pt(.6,.26),pt(.4,.55),pt(.6,.11),pt(.4,.7)]
        f = extract(marks,4/3)
        self.assertEqual(f["arms"],[180,0,0,0])
        self.assertEqual(f["points"][15],[.4,.11])
        marks[15].visibility=.15
        partial=extract(marks,4/3)
        self.assertIsNone(partial["arms"])
        self.assertEqual(partial["arm_parts"],[None,[0,0]])
        stream=PoseStream(None)
        stream.frame={"time":time.monotonic()-1,"people":1}
        self.assertEqual(stream.latest(),{})

    def pose3d(self, upper, lower, image_arm):
        # 原图朝向，左右对称。上臂、前臂向量以米表示，故意允许图像投影与深度冲突。
        def point(x,y,z=0):
            return SimpleNamespace(x=x,y=y,z=z,visibility=1,presence=1)
        screen=[point(.5,.55) for _ in range(33)]
        world=[point(0,0) for _ in range(33)]
        for i,sign in [(11,1),(12,-1)]:
            x=.5+.13*sign
            screen[i]=point(x,.42)
            for j,(dx,dy) in enumerate(image_arm,1):
                screen[i+2*j]=point(x+dx*sign,.42+dy)
            world[i]=point(.19*sign,0,0)
            for j,(dx,dy,dz) in enumerate((upper,lower),1):
                old=world[i+2*j-2]
                world[i+2*j]=point(old.x+dx*sign,old.y+dy,old.z+dz)
        frame=extract(screen,4/3,world)
        return frame,arm_targets(frame["arms"]+[0,0]+frame["swing"])

    def test_horizontal_uses_roll_not_walking_axes(self):
        frame,pulses=self.pose3d((.28,0,-.045),(.25,0,-.04),[(.17,0),(.32,0)])
        self.assertEqual(frame["arms"],[90,0,90,0])
        self.assertEqual(pulses,{6:500,7:500,8:725,14:500,15:500,16:275})
        self.assertEqual(pulses,arm_targets(POSES["plane"][1]))

    def test_front_extension_overlapping_or_reversed_wrist(self):
        for fore in [(0,0,-.26),(.015,0,.20)]:
            for projected in [[(.02,.03),(-.012,0)],[(0,0),(0,0)]]:
                frame,pulses=self.pose3d((0,0,-.28),fore,projected)
                self.assertEqual(frame["arms"],[0,0,0,0])
                self.assertEqual(pulses,{6:575,7:800,8:350,14:425,15:200,16:650})
                self.assertEqual(pulses,arm_targets(POSES["reach"][1]))
                self.assertEqual(score_pose("plane",frame["arms"],None,frame["swing"]),0)

    def test_rear_swing_is_limited_and_straight(self):
        frame,pulses=self.pose3d((0,.23,.16),(0,.21,.145),[(.005,.15),(.01,.27)])
        self.assertEqual(frame["swing"],[-28,-28])
        self.assertTrue(725<pulses[8]<=835 and 165<=pulses[16]<275)
        self.assertEqual([pulses[i] for i in (6,14)],[575,425])

    def test_real_elbow_flexion_is_preserved(self):
        frame,pulses=self.pose3d((.28,0,0),(0,-.24,0),[(.17,0),(.17,-.18)])
        self.assertEqual(frame["arms"],[90,-90,90,-90])
        self.assertLess(pulses[6],300)
        self.assertGreater(pulses[14],700)

    def test_head_filter_ignores_noise_spikes_and_resumes_deliberate_motion(self):
        tracker=HeadTracker()
        for n in range(36):
            point=[.47,-.31] if n%9==4 else [.10*(-1)**n,.07*(-1)**n]
            value=tracker.update(point,[0,0],n/10)
            self.assertIn(value,(None,[0,0]))
        for n in range(36,50):
            value=tracker.update([.45,.26],[0,0],n/10)
        self.assertGreater(value[0],.93)
        self.assertGreater(value[1],.93)
        self.assertIsNone(tracker.update(None,[0,0],5.0))
        self.assertIsNone(tracker.update([-.6,-.6],[0,0],5.1))
        for n in range(52,70):
            value=tracker.update([0,0],[0,0],n/10)
        self.assertEqual(value,[0,0])

    def test_face_direction_fast_turn_and_return(self):
        def normal(yaw,pitch):
            return [[0,0,-math.sin(yaw)*math.cos(pitch)], [0,0,-math.sin(pitch)],
                    [0,0,math.cos(yaw)*math.cos(pitch)]]
        self.assertIsNone(face_angles(normal(math.pi,0)))
        self.assertIsNone(face_angles(normal(float("nan"),0)))
        for sign in (-1,1):
            face=face_angles(normal(sign*.38,-.22))
            self.assertAlmostEqual(face[0],sign*.38)
            self.assertAlmostEqual(face[1],-.22)
            tracker=HeadTracker()
            base=[.01,.02]
            for i,point in enumerate([base,base,face,face]):
                value=tracker.update(point,base,1+i*.1)
                if i==2:
                    self.assertEqual(value,[0,0])
            self.assertGreater(sign*value[0],.89)
            self.assertLess(value[1],-.87)
            self.assertEqual(tracker.update(base,base,1.4),value)
            self.assertEqual(tracker.update(base,base,1.5),[0,0])

    def shoulder_frame(self, angle=0, size=1, hips=True):
        def pt(x,y,z=0,visible=1):
            return SimpleNamespace(x=x,y=y,z=z,visibility=visible,presence=1)
        points=[pt(.5,.5,visible=0) for _ in range(33)]
        for sign,i in ((1,11),(-1,12)):
            points[i]=pt(.5+sign*.12*size*math.cos(angle),.32,-sign*.12*size*math.sin(angle))
            points[i-4]=pt(.5+sign*.05*size,.22)
            if hips:
                points[i+12]=pt(.5+sign*.08*size,.32+.28*size)
        return extract(points,4/3)

    def test_turn_with_stationary_or_invisible_hips(self):
        for hips in (True,False):
            for sign,key in ((-1,"turn_left"),(1,"turn_right")):
                det=StepDetector()
                start=self.shoulder_frame(hips=hips)
                turn=self.shoulder_frame(sign*.36,hips=hips)
                self.assertIsNone(turn["arms"])
                self.assertIsNone(turn["body"].feet)
                self.assertAlmostEqual(turn["body"].yaw,sign*.36)
                actions=[det.update(row["body"],1+i*.09)
                         for i,row in enumerate([start]*8+[turn]*22)]
                self.assertEqual([k for k in actions if k],[key])
                self.assertTrue(det.rearming)

    def test_forward_and_back_with_cropped_feet_and_no_repeats(self):
        for hips in (True,False):
            det=StepDetector()
            ratio=1.09 if hips else 1.16
            rows=[self.shoulder_frame(size=s,hips=hips)["body"]
                  for s in [1]*10+[ratio]*24+[1]*24]
            actions=[det.update(row,1+i*.09) for i,row in enumerate(rows)]
            self.assertEqual([v for v in actions if v],["forward","back"])
            self.assertFalse(det.rearming)

    def test_short_occlusion_drops_pending_turn_but_preserves_facing(self):
        front=Body(0,None,None,None,.32)
        det=StepDetector()
        for i in range(8):
            det.update(front,1+i*.08)
        right=front._replace(yaw=.36)
        for i in range(3):
            self.assertIsNone(det.update(right,1.64+i*.08))
        det.interrupted()
        self.assertIsNone(det.update(right,1.96))
        self.assertAlmostEqual(det.base.yaw,0)
        self.assertEqual([det.update(right,2.06+i*.1) for i in range(3)],
                         [None,None,"turn_right"])
        det.update(right,3.3)
        self.assertEqual(det.angle,21)
        det.update(front,3.4)
        self.assertEqual(det.angle,0)

    def test_mild_turn_keeps_timer_through_jitter_and_approach_noise(self):
        front=Body(0,.26,None,None,.32,.2)
        for sign,turn in ((1,"turn_right"),(-1,"turn_left")):
            det=StepDetector()
            rows=[front]*9
            # 深度估计在 11° 到 15° 之间抖动，同时短暂出现靠近信号。
            for i,angle in enumerate([15,15,11,11,14,11,15,11,15,11]):
                size=1.13 if i in (1,2) else 1
                rows.append(front._replace(yaw=math.radians(sign*angle),torso=.26*size,hips=.2*size))
            actions=[det.update(row,1+i*.09) for i,row in enumerate(rows)]
            self.assertEqual([v for v in actions if v],[turn])

    def test_distance_calibrates_when_hips_enter_later(self):
        det=StepDetector()
        shoulders=Body(0,None,None,None,.32)
        front=Body(0,.28,None,None,.32,.22)
        back=Body(0,.25,None,None,.29,.20)
        actions=[det.update(row,1+i*.08)
                 for i,row in enumerate([shoulders]*10+[front]*14+[back]*20)]
        self.assertEqual([v for v in actions if v],["back"])

    def test_turn_projection_and_one_noisy_size_never_cause_walking(self):
        base=self.shoulder_frame()["body"]
        for noisy in (base._replace(span=.18),base._replace(torso=.34),
                      base._replace(head_width=.18),base._replace(hips=.17),
                      base._replace(yaw=.21,span=.20)):
            det=StepDetector()
            for i,row in enumerate([base]*10+[noisy]*16):
                self.assertIsNone(det.update(row,1+i*.1))

    def test_gaits_are_held_and_never_repeated(self):
        for body,key in [
            ([0,.28,.90,0],"forward"), ([0,.21,.78,0],"back"),
            ([-.45,.25,.85,0],"turn_left"), ([.45,.25,.85,0],"turn_right"),
            ([-.5,.29,.92,0],"turn_left"), ([.5,.29,.92,0],"turn_right"),
            ([0,.25,.85,.6],"step"),([0,.25,.77,0],None), ([0,.29,.85,0],None)]:
            with self.subTest(key=key):
                det=StepDetector()
                for i in range(9):
                    self.assertIsNone(det.update([0,.25,.85,0],1+i*.1))
                results=[det.update(body,2+i*.1) for i in range(28)]
                self.assertEqual([v for v in results if v], [key] if key else [])
                self.assertFalse(any(results[:4]))
                det.update(None,5)
                self.assertIsNone(det.base)

    def test_turn_rebases_distance_and_waits_for_a_new_step(self):
        for sign,direction in [(-1,"turn_left"),(1,"turn_right")]:
            det=StepDetector()
            start=Body(0,.25,.85,0,.26,.19)
            closer=Body(0,.30,.92,0,.31,.23)
            turn=closer._replace(yaw=sign*.45)
            still=[start]*10+[turn]*12+[closer]*16
            self.assertEqual([a for i,b in enumerate(still) if (a:=det.update(b,1+i*.1))],
                             [direction])
            again=Body(0,.34,.96,0,.35,.26)
            self.assertEqual([a for i in range(11) if (a:=det.update(again,4.8+i*.1))],
                             ["forward"])

    def test_local_score(self):
        for task in ARM_TASKS + HEAD_TASKS:
            vector=POSES[task][1]
            self.assertEqual(score_pose(task,vector[:4],vector[4:]),100)
            self.assertLess(score_pose(task,HOME[:4],HOME[4:]),35)
        self.assertEqual(score_pose("left",POSES["right"][1][:4],None),0)
        self.assertIsNone(score_pose("plane",None,None))
        self.assertIsNone(score_pose("up",HOME[:4],None))

    def test_relaxed_raises_diagonal_and_bent_elbow(self):
        for task,arms,swing in [("left",[65,0,32,0],[45,0]),("right",[32,0,65,0],[0,45]),
                                ("both",[65,0,110,0],[45,0])]:
            self.assertGreaterEqual(score_pose(task,arms,None,swing),85)
        frame,_=self.pose3d((.28,0,0),(0,-.24,0),[(.17,0),(.17,-.18)])
        self.assertEqual(score_pose("both",frame["arms"],None,frame["swing"],frame["wrist_heights"]),100)
        for pose in ("plane","reach","left","right"):
            target=POSES[pose][1]
            self.assertLess(score_pose("both",target[:4],None,target[6:] or (0,0)),35)
        self.assertLess(score_pose("left",[110,0,110,0],None),35)
        self.assertEqual(score_pose("plane",[90,0,90,0],None),100)

    def test_every_round_has_a_distinct_recorded_phrase(self):
        folder=Path(__file__).parent/"web"
        cues=json.loads((folder/"speech.json").read_text("utf8"))
        self.assertTrue((folder/"speech.mp3").is_file())
        for stars,lines in enumerate(PRAISE):
            used=set()
            chosen=[praise_for_round(stars,used) for _ in range(ROUNDS)]
            self.assertEqual(len(set(chosen)),ROUNDS)
            self.assertTrue(set(chosen).issubset(lines))
            self.assertTrue(set(lines).issubset(cues))
        for k in ARM_TASKS+HEAD_TASKS:
            self.assertIn(POSES[k][0],cues)
        for score in range(101):
            self.assertIn("平均%d分"%score,cues)
        previous=0
        for offset,duration in sorted(cues.values()):
            self.assertGreater(offset,previous)
            self.assertGreater(duration,.5)
            previous=offset+duration

    def test_ai_is_text_only_and_untrusted(self):
        valid=[[k] for k in ARM_TASKS[:5]]
        for rows,source in [(valid,"千问出题"),([["forward"]]*5,"已改用本地出题")]:
            data={"choices":[{"message":{"content":json.dumps({"rounds":rows})}}]}
            with patch("fah_config.QWEN_API_KEY","test"), patch("fah_qwen._http_post_json",return_value=data) as send:
                quiz,actual=make_quiz(1,False,True)
                self.assertEqual(actual,source)
                self.assertTrue(all(row[0] in ARM_TASKS for row in quiz))
                self.assertIsInstance(send.call_args.args[1]["messages"][0]["content"],str)
        self.assertEqual(len(make_quiz(3,True,False)[0]),5)

    def test_only_named_gaits_read_local_frame_times_without_creating_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"turn_left.d6a"
            db=sqlite3.connect(path)
            try:
                db.execute("CREATE TABLE ActionGroup (Time INT)")
                db.executemany("INSERT INTO ActionGroup VALUES (?)",[(900,),(700,)])
                db.commit()
                groups=load_gaits(directory)
                self.assertEqual(groups["turn_left"],("左转","turn_left",1.6))
                self.assertEqual(groups["turn_right"],GAITS["turn_right"])
                db.execute("UPDATE ActionGroup SET Time=25")
                db.commit()
                self.assertEqual(load_gaits(directory)["turn_left"][2],1.2)
            finally:
                db.close()
            self.assertEqual(list(Path(directory).iterdir()),[path])

    def test_rpc_shape(self):
        rpc=TonyPiRPC("example.invalid")
        with patch.object(rpc,"call",return_value=[True,[]]) as send:
            rpc.bus_servo_set_position(.16,[(8,510),(16,490)])
            send.assert_called_with("SetBusServoPulse",[160,2,8,510,16,490],timeout=0.85)
            rpc.pwm_servo_set_position(.2,[(2,1500),(1,1450)])
            send.assert_called_with("set_pwm_servo",[200,2,2,1500,1,1450],timeout=0.85)
            rpc.play_once(GAITS["forward"][1])
            send.assert_called_with("RunAction",["go_forward_one_step",1],timeout=0.85)

    def test_timeout_distinct_from_rejected_command(self):
        rpc=TonyPiRPC("example.invalid")
        with patch.object(rpc.opener,"open",side_effect=TimeoutError("timed out")) as send:
            with self.assertRaisesRegex(RobotConnectionError,"SetBusServoPulse"):
                rpc.bus_servo_set_position(.16,[(8,700)])
            self.assertEqual(send.call_count,1)
        with patch.object(rpc,"call",return_value=[False,"bad id"]):
            with self.assertRaises(RuntimeError) as failure:
                rpc.bus_servo_set_position(.16,[(8,700)])
            self.assertNotIsInstance(failure.exception,RobotConnectionError)


class FakeRobot:
    def __init__(self):
        self.log=[]
        self.current=arm_targets(HOME)
    def status(self):
        return ""
    def bus_servo_set_position(self,duration,items):
        self.current.update(items)
        self.log.append(("bus",dict(items)))
    def pwm_servo_set_position(self,duration,items):
        self.log.append(("pwm",dict(items)))
    def joint_positions(self):
        return {i:v for i,v in self.current.items() if i<16}
    def play_once(self,action):
        self.log.append(("gait",action))


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.robot=FakeRobot()
        self.app=SimpleNamespace(robot=self.robot,servo=SimpleNamespace(current={},simulate=False),
            busy=threading.Lock(), camera=SimpleNamespace(mock=False,error=""), mock_qwen=False, pose_token=1)
        self.games=game.Games(self.app)
        self.games.vision=SimpleNamespace(watch=lambda:None,error="",latest=self.frame)
        self.people=1
        self.clock=100.
        self.current=HOME

    def frame(self):
        if self.people!=1:
            return {"people":self.people,"time":self.clock}
        return dict(time=self.clock,people=1,arms=self.current[:4],face=[0,0],body=[0,.25,.85,0])

    def session(self,mode,action=None,level=1,**settings):
        return game.Session(self.games,mode,action,level,settings)

    def tick(self,s,seconds):
        self.clock+=seconds
        s.heartbeat=self.clock
        s.check()

    def test_practice_uses_turn_detector_without_granting_control(self):
        yaw=0
        self.games.vision.latest=lambda:dict(time=self.clock,people=self.people,
                                             body=Body(yaw,None,None,None,.28))
        out=[]
        for i in range(29):
            self.clock+=.1
            yaw=0 if i<8 or 14<=i<21 else -.26 if i<14 else .26
            preview=self.games.poll(None,"reset" if i==0 else "turn")["turn_preview"]
            self.assertEqual(preview["goal"],13)
            if preview["intent"]:
                out.append(preview["intent"])
        self.assertEqual(out,["turn_left","turn_right"])
        self.assertIsNone(self.games.poll(None,"reset")["turn_preview"]["angle"])
        self.people=2
        self.assertIsNone(self.games.poll(None,"turn")["turn_preview"]["intent"])
        self.assertIsNone(self.games.session)
        self.assertFalse(self.robot.log or self.app.busy.locked())
        self.games.session=self.session("mirror",walk=True)
        self.assertIsNone(self.games.poll(None,"turn")["turn_preview"])
        self.assertFalse(self.games.session.connected.is_set())

    def test_mirror_backward_step_count_and_interruptions(self):
        for steps,interrupt,count in [(1,None,1),(2,None,2),(2,"stop",1),(2,"lost",1),(2,"many",1)]:
            with self.subTest(steps=steps,interrupt=interrupt):
                self.robot.log.clear()
                start=self.clock
                s=self.session("mirror",walk=True,back_steps=steps)
                def frame():
                    t=self.clock-start
                    if interrupt and 2<t<2.35:
                        return dict(time=self.clock,people=2 if interrupt=="many" else 0)
                    size=1 if t<1 else .85
                    return dict(time=self.clock,people=1,arms=None,
                                body=Body(0,.3*size,None,None,.25*size,.18*size))
                self.games.vision.latest=frame
                def advance(seconds):
                    self.tick(s,seconds)
                    if self.clock-start>8.5 or (interrupt=="stop" and self.clock-start>2):
                        raise game.Cancelled
                s.pause=advance
                with (patch("fah_game.time.monotonic",lambda:self.clock),
                      patch("fah_game.time.sleep",lambda seconds:self.tick(s,seconds)),
                      self.assertRaises(game.Cancelled)):
                    s.mirror()
                self.assertEqual(self.robot.log,[("gait","back_fast")]*count+[("gait","stand")])

    def test_stock_back_times_and_no_repeat_on_timeout(self):
        with patch("fah_game.time.monotonic",lambda:self.clock):
            for mode,count in (("manual",1),("mirror",2)):
                s=self.session(mode,"back",walk=True,back_steps=2)
                calls=[]
                self.robot.play_once=lambda action:calls.append((action,self.clock))
                s.pause=lambda seconds:self.tick(s,seconds)
                s.gait("back")
                self.assertEqual([a for a,_ in calls],["back_fast"]*count+["stand"])
                self.assertEqual(s.state["step_commands"],count)
                self.assertGreaterEqual(calls[1][1]-calls[0][1],1.72-1e-6)
                if count==2:
                    self.assertGreaterEqual(calls[2][1]-calls[1][1],1.22-1e-6)
                self.assertGreaterEqual(self.clock-calls[-1][1],1.12-1e-6)
            for failed in (0,1,2):
                s=self.session("mirror",walk=True,back_steps=2)
                s.pause=lambda seconds:self.tick(s,seconds)
                effects=[None]*failed+[RobotConnectionError("timeout")]
                with patch.object(self.robot,"play_once",side_effect=effects) as play:
                    with self.assertRaises(RobotConnectionError):
                        s.gait("back")
                    self.assertEqual([c.args[0] for c in play.call_args_list],
                                     ["back_fast","back_fast","stand"][:failed+1])
                    self.assertGreater(s.block_until,self.clock)

    def test_all_five_rounds(self):
        for level in (1,2,3):
            s=self.session("copy",level=level)
            praise=[]
            def simulate(seconds):
                self.tick(s,seconds)
                self.current=s.state["pose"] if s.state["phase"]=="try" else HOME
                if s.state["phase"]=="reward":
                    praise.append(s.state["title"])
            s.pause=simulate
            with patch("fah_game.time.monotonic",lambda:self.clock):
                result=s.copy()
            self.assertEqual(result["phase"],"finish")
            self.assertEqual(result["average"],100)
            self.assertEqual(len(set(praise)),5)
            self.assertEqual(s.state["scores"],[100]*5)
            self.assertEqual(self.robot.current,arm_targets(HOME))
            self.assertTrue(all(kind=="bus" for kind,_ in self.robot.log))

    def test_absence_freezes_score(self):
        s=self.session("copy")
        self.people=2
        self.current=POSES["both"][1]
        def absent(seconds):
            self.tick(s,seconds)
            if self.clock>110:
                self.people=1
        s.pause=absent
        with patch("fah_game.time.monotonic",lambda:self.clock):
            self.assertEqual(s.practice("both"),100)
        self.assertGreaterEqual(self.clock,110.28)
        self.assertLess(self.clock,110.4)

    def test_disabled_guards_and_lock(self):
        for key in ["left_go","right_go","back_two","back_start","back_end","stand","back_fast"]:
            code,_=self.games.start({"mode":"manual","action":key,"walk":True})
            self.assertEqual(code,400)
        for key in ["left_go","look_right","stand_slow","step"]:
            code,_=self.games.start({"mode":"manual","action":key})
            self.assertNotEqual(code,200)
        self.assertFalse(self.robot.log)
        code,result=self.games.start({"mode":"manual","action":"right"})
        self.assertEqual(code,200)
        self.assertEqual(self.games.start({"mode":"copy"})[0],409)
        self.games.poll("wrong")
        self.assertFalse(self.robot.log)
        self.games.stop(result["id"])
        self.assertTrue(self.app.busy.acquire(timeout=1))
        self.assertFalse(self.robot.log)

    def test_real_time_and_loss(self):
        s=self.session("mirror")
        def frames(seconds):
            self.tick(s,seconds)
            if self.clock>101:
                self.current=POSES["right"][1]
            if self.clock>102.6 and self.people==1:
                self.people=2
                self.count=len(self.robot.log)
            if self.clock>104:
                raise game.Cancelled
        s.pause=frames
        with patch("fah_game.time.monotonic",lambda:self.clock), self.assertRaises(game.Cancelled):
            s.mirror()
        self.assertEqual(len(self.robot.log),self.count)
        self.assertLess(self.robot.current[7],360)
        self.assertEqual(self.robot.current[8],725)
        last=arm_targets(HOME)
        for kind,params in self.robot.log:
            self.assertEqual(kind,"bus")
            for i,angle in params.items():
                self.assertLessEqual(abs(last[i]-angle),40 if i in (6,14) else 60)
            last.update(params)

    def test_continuous_after_start_and_motion_timeouts(self):
        s=self.session("mirror")
        failures=[]
        stages=[]
        send=self.robot.bus_servo_set_position
        def motion(duration,items):
            if not failures and dict(items).get(7,800)<790:
                failures.append(self.clock)
                raise RobotConnectionError("timeout")
            send(duration,items)
        self.robot.bus_servo_set_position=motion
        def frames(seconds):
            self.tick(s,seconds)
            stages.append(s.state["phase"])
            if failures:
                self.current=POSES["left"][1]
            elif self.clock>101.4:
                self.current=POSES["right"][1]
            if self.clock>106:
                raise game.Cancelled
        s.pause=frames
        replies=iter(["timeout","","timeout",""])
        self.robot.status=lambda:next(replies,"")
        with (patch("fah_game.time.monotonic",lambda:self.clock),
              patch.object(self.robot,"joint_positions",wraps=self.robot.joint_positions) as read,
              self.assertRaises(game.Cancelled)):
            s.mirror()
        if s.monitor.thread:
            s.monitor.thread.join(timeout=1)
        read.assert_called_once()
        self.assertTrue(failures)
        self.assertIn("reconnect",stages)
        self.assertEqual(stages[-1],"mirror")
        self.assertGreater(self.robot.current[15],640)
        self.assertTrue(all(values.get(7,800)==800 for _,values in self.robot.log))

    def test_arm_read_is_async_stale_or_timeout_never_stops_mirror(self):
        s=self.session("mirror")
        release=threading.Event()
        def read():
            release.wait(1)
            return {6:710,7:800,8:725,14:425,15:200}
        self.robot.joint_positions=read
        m=s.monitor
        with patch("fah_game.time.monotonic",lambda:self.clock):
            s.drive(HOME)
            self.clock+=1.2
            m.poll(s.arm_sent)
            self.assertTrue(m.thread.is_alive())
            s.drive(POSES["right"][1])
            release.set()
            m.thread.join(timeout=1)
            m.poll(s.arm_sent)
            self.assertFalse(m.suspect or m.blocked)
            self.clock+=5.1
            with patch.object(self.robot,"joint_positions",side_effect=RobotConnectionError("timeout")):
                m.poll(s.arm_sent)
                m.thread.join(timeout=1)
                m.poll(s.arm_sent)
            self.assertTrue(m.unavailable and m.warning)
            s.heartbeat=self.clock
            s.drive(POSES["left"][1])
            self.assertGreater(self.robot.current[15],640)

    def test_arm_read_requires_two_consistent_failures(self):
        for repeated in (False,True):
            s=self.session("mirror")
            m=s.monitor
            self.clock+=1
            s.heartbeat=self.clock
            with patch("fah_game.time.monotonic",lambda:self.clock):
                s.drive(HOME)
                self.robot.current[6]=680
                self.clock+=1.2
                m.poll(s.arm_sent)
                m.thread.join(timeout=1)
                m.poll(s.arm_sent)
                self.assertEqual(m.suspect,{6})
                self.assertFalse(m.blocked)
                if not repeated:
                    self.robot.current[6]=575
                self.clock+=.8
                m.poll(s.arm_sent)
                m.thread.join(timeout=1)
                m.poll(s.arm_sent)
                self.assertEqual(m.blocked,{6} if repeated else set())
                s.heartbeat=self.clock
                s.drive(POSES["both"][1])
                self.assertEqual(6 in self.robot.log[-1][1],not repeated)
                self.assertIn(8,self.robot.log[-1][1])

    def test_visible_side_keeps_moving_and_returns_without_recalibration(self):
        s=self.session("mirror",head=True)
        def frame():
            f=self.frame()
            if 101<self.clock<103:
                f.update(arms=None,arm_parts=[None,[150,30]],face=[.4,0])
            if 103<=self.clock<105:
                return {"people":0,"time":self.clock}
            if self.clock>=105:
                f.update(arms=POSES["left"][1][:4])
            return f
        self.games.vision.latest=frame
        def frames(seconds):
            self.tick(s,seconds)
            if self.clock>106.8:
                raise game.Cancelled
        s.pause=frames
        with patch("fah_game.time.monotonic",lambda:self.clock), self.assertRaises(game.Cancelled):
            s.mirror()
        self.assertTrue(any(v.get(7,800)<400 and 15 not in v for k,v in self.robot.log if k=="bus"))
        self.assertTrue(any(v.get(2,1500)>1550 for k,v in self.robot.log if k=="pwm"))
        self.assertGreater(self.robot.current[15],640)

    def test_turn_count_is_bounded_before_start(self):
        for turns in (None,True,False,0,-1,4,6,100,"2",1.5,[],{}):
            code,_=self.games.start(dict(mode="manual",walk=True,action="turn_right",turn_steps=turns))
            self.assertEqual(code,400)
        self.assertFalse(self.app.busy.locked() or self.robot.log)

    def test_manual_turns_use_the_stock_rpc_and_wait_for_each_cycle(self):
        rpc=TonyPiRPC("example.invalid")
        self.app.robot=rpc
        calls=[]
        def receive(method,params,timeout):
            calls.append((self.clock,method,params))
            return [True,[]]
        with patch("fah_game.time.monotonic",lambda:self.clock),patch.object(rpc,"call",receive):
            for turns in (1,2,3,5):
                for direction in ("turn_left","turn_right"):
                    calls.clear()
                    s=self.session("manual",direction,walk=True,turn_steps=turns)
                    s.pause=lambda seconds:self.tick(s,seconds)
                    result=s.manual()
                    self.assertEqual(result["phase"],"done")
                    self.assertEqual([(m,p) for _,m,p in calls],[("RunAction",[direction,1])]*turns)
                    stamps=[t for t,_,_ in calls]+[self.clock]
                    for a,b in zip(stamps,stamps[1:]):
                        self.assertGreaterEqual(b-a,1.42-1e-6)

    def test_head_base_uses_final_stable_front_and_rejects_side_look(self):
        s=self.session("mirror",head=True)
        for i in range(12):
            s.sample_face(dict(time=1+i*.1,face=[math.radians(16),0]),preparing=True)
        self.assertIsNone(s.base_face)
        for i in range(12):
            s.sample_face(dict(time=3+i*.1,face=[math.radians(7 if i<5 else 0),0]),preparing=True)
        self.assertEqual(s.base_face,[0,0])
        s.sample_face(dict(time=4.5,face=[math.radians(8),0]))
        self.assertEqual(s.base_face,[0,0])

    def test_mirror_head_symmetric_at_moderate_angles_and_at_limits(self):
        s=self.session("mirror",head=True)
        reference=[math.radians(2),.05]
        tracker=HeadTracker()
        targets=[]
        with patch("fah_game.time.monotonic",lambda:self.clock):
            for yaw in [0,12,18,0,-12,-18,0]:
                for _ in range(11):
                    self.tick(s,.09)
                    value=tracker.update([reference[0]+math.radians(yaw),reference[1]],reference,self.clock)
                    if value is not None:
                        s.drive([0,0,0,0,*value],arms=False,head=True,smooth=True)
                targets.append((s.pwm_sent[2],s.state["head_pan"]))
        self.assertEqual(targets,[(1500,0),(1663,57),(1786,100),(1500,0),
                                  (1337,-57),(1214,-100),(1500,0)])
        self.assertEqual(len(self.robot.log),7)

    def test_mirror_turn_immediately_after_calibration_without_arms_or_legs(self):
        s=self.session("mirror",walk=True,head=True)
        def frame():
            turning=self.clock>=100.70
            return dict(time=self.clock, people=1, arms=None, face_source="face",
                        body=Body(-.39 if turning else 0,None,None,None,.32),
                        face=[.35 if turning else 0,0])
        self.games.vision.latest=frame
        def advance(seconds):
            self.tick(s,seconds)
            if self.clock>109:
                raise game.Cancelled
        s.pause=advance
        with patch("fah_game.time.monotonic",lambda:self.clock), self.assertRaises(game.Cancelled):
            s.mirror()
        self.assertEqual([v for k,v in self.robot.log if k=="gait"],["turn_left"]*3)
        self.assertFalse(any(k=="bus" for k,v in self.robot.log))
        self.assertTrue(any(v.get(2,0)>1650 for k,v in self.robot.log if k=="pwm"))
        self.assertEqual(s.state["last_step"],"左转 3 / 3")
        self.assertEqual(s.state["step_commands"],3)
        self.assertEqual(s.state["head_angle"],20)
        self.assertEqual(s.state["phase"],"mirror")

    def test_stop_while_reconnecting(self):
        s=self.session("mirror")
        self.robot.status=lambda:"timeout"
        def cancel(seconds):
            self.assertEqual(s.state["phase"],"reconnect")
            s.cancel.set()
            self.tick(s,seconds)
        s.pause=cancel
        with self.assertRaises(game.Cancelled):
            s.mirror()
        self.assertFalse(self.robot.log)

    def test_uncertain_turn_does_not_repeat_or_walk_after_reconnect(self):
        s=self.session("mirror",walk=True)
        def frame():
            f=self.frame()
            if self.clock>101.7:
                f["body"]=[-.5,.31,.91,0]
            return f
        self.games.vision.latest=frame
        def frames(seconds):
            self.tick(s,seconds)
            if self.clock>105:
                raise game.Cancelled
        s.pause=frames
        with (patch("fah_game.time.monotonic",lambda:self.clock),
              patch.object(self.robot,"play_once",side_effect=RobotConnectionError("timeout")) as move,
              self.assertRaises(game.Cancelled)):
            s.mirror()
        move.assert_called_once_with("turn_left")
        self.assertEqual(s.state["phase"],"mirror")

    def test_timeout_mid_turn_does_not_reverse_when_player_faces_front(self):
        s=self.session("mirror",walk=True)
        def frame():
            yaw=.36 if 101<self.clock<106 else 0
            return dict(time=self.clock,people=1,arms=None,body=Body(yaw,.25,.84,0))
        self.games.vision.latest=frame
        def advance(seconds):
            self.tick(s,seconds)
            if self.clock>109:
                raise game.Cancelled
        s.pause=advance
        def send(action):
            self.robot.log.append(("gait",action))
            if len(self.robot.log)==2:
                raise RobotConnectionError("timeout")
        self.robot.play_once=send
        with patch("fah_game.time.monotonic",lambda:self.clock), self.assertRaises(game.Cancelled):
            s.mirror()
        self.assertEqual(self.robot.log,[("gait","turn_right")]*2)
        self.assertEqual(s.state["shoulder_angle"],0)

    def test_turns_cancel_when_lost_or_stopped_and_never_append_forward(self):
        for interrupt in ["absent","stop","continue"]:
            self.robot.log.clear()
            s=self.session("mirror",walk=True)
            start=self.clock
            def advance(seconds):
                self.tick(s,seconds)
                self.people=1
                if .2<self.clock-start<.55:
                    if interrupt=="absent":
                        self.people=0
                    if interrupt=="stop":
                        s.cancel.set()
            s.pause=advance
            with patch("fah_game.time.monotonic",lambda:self.clock):
                if interrupt=="stop":
                    with self.assertRaises(game.Cancelled):
                        s.gait("turn_right")
                else:
                    s.gait("turn_right")
            expected=[("gait","turn_right")]
            if interrupt=="continue":
                expected=expected*3
            self.assertEqual(self.robot.log,expected)

    def test_heartbeat_and_head(self):
        s=self.session("mirror",head=True)
        s.drive(POSES["look_left"][1],head=True,arms=False)
        self.assertEqual(self.robot.log,[("pwm",{2:1214,1:1500})])
        s.heartbeat-=3
        with self.assertRaises(game.Cancelled):
            s.drive(HOME)
        self.assertEqual(len(self.robot.log),1)

    def test_pwm_uses_two_timed_sweeps_without_restarting_in_flight(self):
        s=self.session("mirror",head=True)
        logs=[]
        def record(duration,items):
            logs.append((self.clock,duration,dict(items)))
        self.robot.pwm_servo_set_position=record
        with patch("fah_game.time.monotonic",lambda:self.clock):
            for n in range(70):
                self.tick(s,.08)
                sign=1 if n<30 else -1
                s.drive([0,0,0,0,sign,sign],arms=False,head=True,smooth=True)
        self.assertEqual([log[2] for log in logs],[{2:1786,1:1312},{2:1214,1:1688}])
        for (stamp,duration,old),(next_stamp,next_duration,new) in zip(logs,logs[1:]):
            self.assertGreaterEqual(next_stamp-stamp,duration-.001)
            for key in new.keys() & old.keys():
                self.assertLessEqual(abs(new[key]-old[key]),1250*next_duration)

    def test_arm_feedback_mismatch(self):
        s=self.session("manual","right")
        s.pause=lambda seconds:self.tick(s,seconds)
        with patch("fah_game.time.monotonic",lambda:self.clock):
            self.assertIn("16",s.manual()["hint"])
            self.robot.joint_positions=lambda:arm_targets(HOME)
            with self.assertRaisesRegex(RuntimeError,"7"):
                s.manual()

    def test_connection_failure_stops_session(self):
        self.robot.status=lambda:"offline"
        code,result=self.games.start({"mode":"manual","action":"both"})
        self.assertEqual(code,200)
        self.games.poll(result["id"])
        self.assertTrue(self.app.busy.acquire(timeout=1))
        state=self.games.poll(None)["game"]
        self.assertEqual((state["phase"],state["hint"]),("error","offline"))
        self.assertFalse(self.robot.log)

    def test_stale_owner_cannot_restart_after_timeout(self):
        s=self.session("mirror")
        self.games.session=s
        s.heartbeat-=5
        self.games.poll(s.id)
        self.assertTrue(s.cancel.is_set())
        self.assertFalse(s.connected.is_set())


if __name__=="__main__":
    unittest.main()
