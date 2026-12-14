' Start the watchdog without any console window.
' bWaitOnReturn=True keeps wscript alive for the whole watchdog lifetime,
' so the scheduled task stays in Running state and IgnoreNew prevents duplicates.
Set sh = CreateObject("WScript.Shell")
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""D:\Potential-tools\scripts\watchdog.ps1""", 0, True
