Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
desktopDir = shell.SpecialFolders("Desktop")
lnkPath = fso.BuildPath(desktopDir, "GB Playground.lnk")

Set lnk = shell.CreateShortcut(lnkPath)
lnk.TargetPath = fso.BuildPath(appDir, "GB Playground.vbs")
lnk.WorkingDirectory = appDir
lnk.IconLocation = fso.BuildPath(appDir, "icon.ico")
lnk.Description = "GB Playground - Omni Prep, Upscaler & PromptDrop"
lnk.Save

MsgBox "Shortcut 'GB Playground' berhasil dibuat di Desktop!", 64, "GB Playground"
