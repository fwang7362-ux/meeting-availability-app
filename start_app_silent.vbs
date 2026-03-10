Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = "C:\AnnWang_CPP\Codex\Project1"
shell.Run "cmd /c .venv\Scripts\pythonw.exe launch_app.py", 0, False
