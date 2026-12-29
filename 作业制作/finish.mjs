import path from 'node:path';
import fs from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
const d=process.env.SKILL_DIR;
const {finalizePresentation}=await import(pathToFileURL(path.join(d,'container_tools','artifact_tool_utils.mjs')).href);
const file=process.argv[2]||'final';
const work=path.resolve('..'),tmp=path.resolve('.');
const opts={workspaceDir:work, candidatePath:path.join(tmp,'draft.pptx'),finalPath:path.join(tmp,'validated',file+'.pptx'),pythonExecutable:process.env.RUNTIME_PYTHON,
  integrityValidatorPath:path.join(d,'container_tools/inspect_presentation_package_integrity.py'),
  layoutValidatorPath:path.join(d,'container_tools/inspect_presentation_layout_geometry.py'),
  layoutArgs:['--expected-slide-size-emu','12192000,6858000','--validate-bullet-geometry'],
  requiredNativeTableOwnerSlides:[],requiredNativeChartOwnerSlides:[],
  fontPolicy:JSON.parse(await fs.readFile('policy.json','utf8')),verifyArtifactToolImport:true,receiptPath:path.join(tmp,file+'.validation.json')};
try{let result=await finalizePresentation(opts);console.log('final',file,result.finalPath)}catch(e){console.log(e.message.slice(0,2000));await fs.writeFile('validate-error.txt',String(e.stack)+'\n'+JSON.stringify(e,null,2)); process.exitCode=1}
