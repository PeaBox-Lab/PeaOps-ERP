' PeaOps desktop launcher - starts the Docker stack with no visible console window.
' Window style 0 = hidden; False = do not wait for the batch file to finish.
Option Explicit
Dim shell, root, bat, log, url, health, http, deadline, ready

Set shell = CreateObject("WScript.Shell")
root = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\deployment\desktop\") - 1)
bat = root & "\deployment\desktop\peaops-start.cmd"
log = root & "\deployment\desktop\peaops-launcher.log"

If Not CreateObject("Scripting.FileSystemObject").FileExists(bat) Then
    MsgBox "PeaOps launcher not found:" & vbCrLf & bat, 16, "PeaOps"
    WScript.Quit 1
End If

' Start the stack silently; output goes to peaops-launcher.log.
shell.Run """" & bat & """", 0, False

url = shell.ExpandEnvironmentStrings("%PEAOPS_URL%")
If InStr(url, "%PEAOPS_URL%") > 0 Or url = "" Then url = "http://127.0.0.1:8080/"
If Right(url, 1) <> "/" Then url = url & "/"
health = url & "api/v1/health/ready"

' Wait for the API to become healthy before opening the browser. Ignore
' self-signed certificate errors for local HTTPS installs.
ready = False
deadline = DateAdd("s", 60, Now)
Set http = CreateObject("WinHttp.WinHttpRequest.5.1")
http.Option(4) = 13056 ' Ignore all certificate errors (self-signed local installs)
Do While Now < deadline
    On Error Resume Next
    http.Open "GET", health, False
    http.Send
    If Err.Number = 0 And http.Status = 200 Then ready = True
    Err.Clear
    On Error GoTo 0
    If ready Then Exit Do
    WScript.Sleep 1000
Loop

If Not ready Then
    MsgBox "PeaOps did not become healthy within 60 seconds. Check:" & vbCrLf & log, 48, "PeaOps"
Else
    shell.Run """" & url & """", 1, False
End If
