Option Explicit
Dim fso, shell, appDir, desktopDir, lnkPath, lnk, pywPath

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
desktopDir = shell.SpecialFolders("Desktop")
lnkPath = fso.BuildPath(desktopDir, "GB Playground.lnk")

pywPath = FindPythonWWithPyQt6(shell, fso)
If pywPath = "" Then
    MsgBox "Could not find a Python installation with PyQt6 installed." & vbCrLf & vbCrLf & _
           "Run this first:" & vbCrLf & "pip install -r requirements.txt", 16, "GB Playground"
    WScript.Quit 1
End If

Set lnk = shell.CreateShortcut(lnkPath)
lnk.TargetPath = pywPath
lnk.Arguments = """" & appDir & "\app.py"""
lnk.WorkingDirectory = appDir
lnk.IconLocation = fso.BuildPath(appDir, "icon.ico")
lnk.Description = "GB Playground - Omni Prep, Upscaler & PromptDrop"
lnk.Save

MsgBox "Shortcut 'GB Playground' berhasil dibuat di Desktop!", 64, "GB Playground"

Function FindPythonWWithPyQt6(sh, fs)
    Dim exec, line, pyExe, rc
    FindPythonWWithPyQt6 = ""
    On Error Resume Next
    Set exec = sh.Exec("cmd /c where pythonw")
    Do While Not exec.StdOut.AtEndOfStream
        line = Trim(exec.StdOut.ReadLine)
        If line <> "" And fs.FileExists(line) And InStr(LCase(line), "windowsapps") = 0 Then
            pyExe = Replace(line, "pythonw.exe", "python.exe", 1, -1, 1)
            If fs.FileExists(pyExe) Then
                rc = sh.Run("""" & pyExe & """ -c ""import PyQt6""", 0, True)
                If rc = 0 Then
                    FindPythonWWithPyQt6 = line
                    Exit Function
                End If
            End If
        End If
    Loop
    On Error GoTo 0
End Function
