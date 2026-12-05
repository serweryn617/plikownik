# Running `plikownik watch` at login

> These steps have not been tested yet. Check first that `watch` works well when
> started by hand, especially on Windows.

## Before you start

Run `uv sync` in the repository and add your folders to the **default** database
(without `--db`):

```sh
uv run plikownik add ~/Documents
```

## Windows (Task Scheduler)

Run in PowerShell, with `$repo` set to your copy of the repository:

```powershell
$repo = "C:\path\to\plikownik"
$action = New-ScheduledTaskAction -Execute "$repo\.venv\Scripts\pythonw.exe" -Argument "-m plikownik watch"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName plikownik -Action $action -Trigger $trigger -Settings $settings
Start-ScheduledTask -TaskName plikownik
```

`pythonw` runs without a console window. If you get "Access is denied", run
PowerShell as administrator.

To remove the task:

```powershell
Stop-ScheduledTask -TaskName plikownik
Unregister-ScheduledTask -TaskName plikownik
```

Then check in Task Manager that the Python process is really gone.

## Linux (systemd user service)

Create `~/.config/systemd/user/plikownik.service`. `%h` is your home directory;
adjust the path to your copy of the repository.

```ini
[Unit]
Description=plikownik watch

[Service]
ExecStart=%h/plikownik/.venv/bin/plikownik watch
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
```

Enable and start it, then follow the log:

```sh
systemctl --user daemon-reload
systemctl --user enable --now plikownik
journalctl --user -u plikownik -f
```

To remove it:

```sh
systemctl --user disable --now plikownik
rm ~/.config/systemd/user/plikownik.service
systemctl --user daemon-reload
```

## Limitations

- **No logs on Windows:** with `pythonw` you see no errors, and nothing tells you
  that the process has stopped.
- **Runs the checked-out code:** autostart uses whatever branch is selected in
  the repository folder. On a branch without `watch` it will fail.
- **One instance only:** nothing enforces this yet, so do not start a second
  `watch` while the task or service is running.
