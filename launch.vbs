Option Explicit

Dim files, shell, root, python, launcher, command, errorText
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = files.GetParentFolderName(WScript.ScriptFullName)
python = files.BuildPath(root, ".venv\Scripts\pythonw.exe")
launcher = files.BuildPath(root, "launcher_ui.py")

If Not files.FileExists(python) Or Not files.FileExists(launcher) Then
    MsgBox "Die lokale Python-Umgebung oder der Starter fehlt. Bitte build.bat ausfuehren.", vbCritical, "PaperB&W"
    WScript.Quit 1
End If

command = Chr(34) & python & Chr(34) & " " & Chr(34) & launcher & Chr(34)
On Error Resume Next
shell.Run command, 0, False
If Err.Number <> 0 Then
    errorText = Err.Description
    On Error GoTo 0
    MsgBox "PaperB&W konnte nicht gestartet werden: " & errorText, vbCritical, "PaperB&W"
    WScript.Quit 1
End If
On Error GoTo 0
