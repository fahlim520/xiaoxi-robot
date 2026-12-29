# 课堂演示和说明的源文件

执行 demo.py 可用核心源码生成离线网页。manual.html 是项目说明的可打印源文件。browser.py 与 manual.py 用于 Windows 上的 Chrome 截图和导出，需安装 websocket-client。请在本目录运行。演示用示例数据，不调用摄像头或硬件。

- pack.py 从主项目整理课程精简版。zipcheck.py 重新打包并进行文件检查、模拟测试和浏览器验收，会调用语音模型准备程序。
- build.mjs、finish.mjs 是当时生成初稿用的脚本，依赖原制作环境中的 @oai/artifact-tool 和 SKILL_DIR。view.ps1 用 Windows 桌面版 PowerPoint 导出页面供检查。
- 提交版 PPT 在生成初稿后又手工修改过。请直接使用小熙课程作业目录里的匿名版，初稿脚本不会还原后续编辑。
