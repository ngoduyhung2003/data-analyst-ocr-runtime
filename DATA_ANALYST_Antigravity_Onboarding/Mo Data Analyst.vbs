Option Explicit
Dim shell, fs, launcher
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
launcher = fs.BuildPath(fs.GetParentFolderName(WScript.ScriptFullName), "demo-beta\open-dashboard.ps1")
shell.Run "powershell.exe -NoProfile -STA -WindowStyle Hidden -File """ & launcher & """", 0, False
