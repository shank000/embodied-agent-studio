param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Za-z0-9_.-]+@(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])$')]
    [string]$Server,

    [ValidateRange(1, 65535)]
    [int]$LocalPort = 18000,

    [ValidateRange(1, 65535)]
    [int]$RemotePort = 8000,

    [ValidateRange(1, 65535)]
    [int]$SshPort = 22,

    [string]$IdentityFile
)

$ErrorActionPreference = 'Stop'
$sshCommand = Get-Command ssh -CommandType Application -ErrorAction Stop
$sshArguments = @(
    '-N', '-T',
    '-o', 'ExitOnForwardFailure=yes',
    '-o', 'ServerAliveInterval=30',
    '-o', 'ServerAliveCountMax=3',
    '-o', 'ConnectTimeout=15',
    '-o', 'StrictHostKeyChecking=yes',
    '-p', "$SshPort",
    '-L', "127.0.0.1:${LocalPort}:127.0.0.1:${RemotePort}"
)
if ($IdentityFile) {
    $identityPath = (Resolve-Path -LiteralPath $IdentityFile -ErrorAction Stop).Path
    $sshArguments += @('-i', $identityPath)
}
$sshArguments += $Server

Write-Host "Remote workbench: http://127.0.0.1:$LocalPort/"
Write-Host 'Keep this terminal open. Ctrl+C disconnects the tunnel; it does not stop the remote workbench.'
Write-Host 'The SSH host key must already be verified in known_hosts. Passwords are entered directly into SSH.'
& $sshCommand.Source @sshArguments
if ($LASTEXITCODE -ne 0) {
    throw "SSH tunnel exited with code $LASTEXITCODE. Check the SSH connection and local port availability."
}
