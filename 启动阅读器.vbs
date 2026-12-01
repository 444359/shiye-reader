Option Explicit
Dim shell, fso, base, py, cmd
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

base = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = base

py = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python312\python.exe"
If Not fso.FileExists(py) Then
  py = "python"
End If

cmd = """" & py & """ """ & base & "\server.py"" --open"

On Error Resume Next
shell.Run cmd, 0, False
If Err.Number <> 0 Then
  MsgBox "Python 3 was not found. Run the .cmd launcher once to see details.", vbExclamation, "Shiye Reader"
End If
On Error GoTo 0
