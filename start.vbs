' Starts Sol without a console window, and starts it again if it ever crashes.
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = folder
crashes = 0
Do
  began = Now
  code = shell.Run("""" & folder & "\.venv\Scripts\pythonw.exe"" -m solark", 0, True)
  If code = 0 Then Exit Do   ' turned off on purpose
  If code = 42 Then          ' asked to restart herself
    crashes = 0
  Else
    If DateDiff("s", began, Now) < 120 Then crashes = crashes + 1 Else crashes = 1
    If crashes >= 5 Then Exit Do
    WScript.Sleep 3000 * crashes
  End If
Loop
