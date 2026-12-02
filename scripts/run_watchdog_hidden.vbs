Set sh = CreateObject("WScript.Shell")
sh.Run """C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""D:\Potential-tools\scripts\watchdog_app.ps1""", 0, False
