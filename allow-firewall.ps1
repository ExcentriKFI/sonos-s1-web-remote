# Allows phones on your LOCAL network (only) to reach the remote, on private networks only.
# Run once, in PowerShell opened "as administrator":
#   powershell -ExecutionPolicy Bypass -File .\allow-firewall.ps1
$port = 8000   # keep in sync with PORT in sonos_remote.py
Get-NetFirewallRule -DisplayName "Sonos S1 Web Remote" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName "Sonos S1 Web Remote" -Direction Inbound -Action Allow `
  -Protocol TCP -LocalPort $port -RemoteAddress LocalSubnet -Profile Private | Out-Null
Write-Host "Firewall rule added: TCP $port, local subnet only, private networks only."
# Note: if Windows asked about python.exe on first start and you chose "Block", that block rule
# wins over this one: remove it in "Windows Defender Firewall with Advanced Security" > Inbound Rules.
