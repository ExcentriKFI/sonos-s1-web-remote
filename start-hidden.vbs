' Starts the Sonos S1 Web Remote with no visible window (log: cache\remote.log).
' Put a shortcut to this file in the Startup folder (Win+R, shell:startup) to start it with Windows.
' Optional argument: --open (also opens the page in the browser).
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
sh.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)
args = " sonos_remote.py --log"
For Each a In WScript.Arguments
  args = args & " " & a
Next
' python.exe must be on PATH (tick "Add python.exe to PATH" when installing Python).
sh.Run "python.exe" & args, 0, False
