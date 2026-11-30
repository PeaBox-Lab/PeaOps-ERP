' Stop the PeaOps stack silently (no console window).
Option Explicit
Dim shell, root, bat
Set shell = CreateObject("WScript.Shell")
root = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\deployment\desktop\") - 1)
bat = root & "\deployment\desktop\peaops-stop.cmd"
shell.Run """" & bat & """", 0, False
