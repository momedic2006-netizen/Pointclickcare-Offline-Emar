# Remove the hourly local eMAR sync task.
$ErrorActionPreference = "Stop"
$taskName = "LocalEmarHourlySync"
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
  Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
  Write-Host "Removed scheduled task $taskName"
} else {
  Write-Host "Scheduled task $taskName was not installed."
}
