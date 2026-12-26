# Enable FreeSWITCH softphone registration and bidirectional audio.
# Required environment variables:
#   FS_PUBLIC_IP, FS_PRIVATE_IP, FS_LAB_PASSWORD
# Optional:
#   FS_ROOT, FS_EVENT_SOCKET_CONF, FS_CLI
$ErrorActionPreference = 'Stop'

function Require-Env([string]$name) {
    $value = [Environment]::GetEnvironmentVariable($name)
    if (-not $value) { throw "$name is required" }
    return $value
}

function Backup-File([string]$path, [string]$backup) {
    if (Test-Path $path) {
        $name = ($path -replace '[:\\]', '_')
        Copy-Item $path (Join-Path $backup $name) -Force
    }
}

function Get-EslPassword {
    $envPassword = [Environment]::GetEnvironmentVariable('FS_ESL_PASSWORD')
    if ($envPassword) { return $envPassword }
    $conf = if ($env:FS_EVENT_SOCKET_CONF) { $env:FS_EVENT_SOCKET_CONF } else { 'C:\Program Files\FreeSWITCH\conf\autoload_configs\event_socket.conf.xml' }
    [xml]$xml = Get-Content $conf
    foreach ($param in $xml.SelectNodes('//param')) {
        if ($param.name -eq 'password' -and $param.value) { return $param.value }
    }
    throw 'FS_ESL_PASSWORD is required'
}

function Set-UncommentedParam([string]$text, [string]$name, [string]$value) {
    $pattern = '(?m)^(?!\s*<!--)(.*<param\s+name="' + [regex]::Escape($name) + '"\s+value=")[^"]*(")'
    if ($text -match $pattern) {
        return [regex]::Replace($text, $pattern, ('${1}' + $value + '${2}'), 1)
    }
    $commented = '<!--\s*<param\s+name="' + [regex]::Escape($name) + '"\s+value="[^"]*"\s*/>\s*-->'
    if ($text -match $commented) {
        return [regex]::Replace($text, $commented, ('<param name="' + $name + '" value="' + $value + '"/>'), 1)
    }
    throw "param $name not found"
}

$root = if ($env:FS_ROOT) { $env:FS_ROOT } else { 'C:\Program Files\FreeSWITCH' }
$conf = Join-Path $root 'conf'
$cli = if ($env:FS_CLI) { $env:FS_CLI } else { Join-Path $root 'fs_cli.exe' }
$publicIp = Require-Env 'FS_PUBLIC_IP'
$privateIp = Require-Env 'FS_PRIVATE_IP'
$labPassword = Require-Env 'FS_LAB_PASSWORD'
$eslPassword = Get-EslPassword
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$backup = Join-Path $env:TEMP ('ccis-softphone-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force -Path $backup | Out-Null

$internal = Join-Path $conf 'sip_profiles\internal.xml'
$vars = Join-Path $conf 'vars.xml'
$acl = Join-Path $conf 'autoload_configs\acl.conf.xml'
$switch = Join-Path $conf 'autoload_configs\switch.conf.xml'
$dialplan = Join-Path $conf 'dialplan\default.xml'
$userDir = Join-Path $conf 'directory\default'
foreach ($p in @($internal, $vars, $acl, $switch, $dialplan, (Join-Path $userDir '1000.xml'))) {
    Backup-File $p $backup
}

$xml = Get-Content $internal -Raw
$xml = Set-UncommentedParam $xml 'sip-ip' $privateIp
$xml = Set-UncommentedParam $xml 'rtp-ip' $privateIp
$xml = Set-UncommentedParam $xml 'ext-sip-ip' $publicIp
$xml = Set-UncommentedParam $xml 'ext-rtp-ip' $publicIp
$xml = Set-UncommentedParam $xml 'aggressive-nat-detection' 'true'
$xml = Set-UncommentedParam $xml 'nat-options-ping' 'true'
$xml = Set-UncommentedParam $xml 'NDLB-force-rport' 'true'
$xml = Set-UncommentedParam $xml 'NDLB-received-in-nat-reg-contact' 'true'
[System.IO.File]::WriteAllText($internal, $xml)

$xml = Get-Content $vars -Raw
$xml = $xml -replace 'data="domain=[^"]+"', ('data="domain=' + $publicIp + '"')
$xml = $xml -replace 'data="default_password=[^"]+"', ('data="default_password=' + $labPassword + '"')
if ($xml -notmatch [regex]::Escape('external_rtp_ip=' + $publicIp)) {
    $xml = $xml -replace ('(<X-PRE-PROCESS cmd="set" data="domain=' + [regex]::Escape($publicIp) + '"/>)'),
        ('$1' + "`r`n  <X-PRE-PROCESS cmd=`"set`" data=`"external_rtp_ip=$publicIp`"/>`r`n  <X-PRE-PROCESS cmd=`"set`" data=`"external_sip_ip=$publicIp`"/>")
}
[System.IO.File]::WriteAllText($vars, $xml)

$xml = Get-Content $acl -Raw
if ($xml -notmatch [regex]::Escape($publicIp + '/32')) {
    $xml = $xml -replace '(<list name="domains" default="deny">\s*<node type="allow" domain="\$\$\{domain\}"/>)',
        ('$1' + "`r`n    <node type=`"allow`" cidr=`"$publicIp/32`"/>`r`n    <node type=`"allow`" cidr=`"$privateIp/32`"/>`r`n    <node type=`"allow`" cidr=`"127.0.0.1/32`"/>")
    [System.IO.File]::WriteAllText($acl, $xml)
}

$xml = Get-Content $switch -Raw
$xml = $xml -replace '<!--\s*<param name="rtp-start-port" value="16384"/>\s*-->', '<param name="rtp-start-port" value="16384"/>'
$xml = $xml -replace '<!--\s*<param name="rtp-end-port" value="32768"/>\s*-->', '<param name="rtp-end-port" value="16484"/>'
[System.IO.File]::WriteAllText($switch, $xml)

$template = Get-Content (Join-Path $here 'directory_user.xml') -Raw
foreach ($id in @('1000', '2000', '2001', '2002')) {
    $body = $template.Replace('LABEXT', $id).Replace('LABPASS', $labPassword)
    [System.IO.File]::WriteAllText((Join-Path $userDir ($id + '.xml')), $body)
}

$park = Get-Content (Join-Path $here '00_ccis.xml') -Raw
$lab = Get-Content (Join-Path $here 'lab_extensions.xml') -Raw
$dp = Get-Content $dialplan -Raw
$parkExtension = [regex]::Match($park, '(?s)<extension name="ccis_park_unscreened">.*?</extension>').Value
if (-not $parkExtension) { throw '00_ccis.xml is missing ccis_park_unscreened' }
if ($dp -notmatch 'ccis_park_unscreened') {
    $dp = $dp -replace '(<context name="default">)', ('$1' + "`r`n    " + $parkExtension)
} else {
    $dp = [regex]::Replace($dp, '(?s)<extension name="ccis_park_unscreened">.*?</extension>', $parkExtension, 1)
}
if ($dp -notmatch 'ccis_lab_extensions') {
    $dp = $dp -replace '(<extension name="Local_Extension">)', ($lab + "`r`n    <extension name=`"Local_Extension`">")
}
[System.IO.File]::WriteAllText($dialplan, $dp)

netsh advfirewall firewall delete rule name='CCIS FreeSWITCH SIP' | Out-Null
netsh advfirewall firewall delete rule name='CCIS FreeSWITCH SIP TCP' | Out-Null
netsh advfirewall firewall delete rule name='CCIS FreeSWITCH RTP' | Out-Null
netsh advfirewall firewall add rule name='CCIS FreeSWITCH SIP' dir=in action=allow protocol=UDP localport=5060 | Out-Null
netsh advfirewall firewall add rule name='CCIS FreeSWITCH SIP TCP' dir=in action=allow protocol=TCP localport=5060 | Out-Null
netsh advfirewall firewall add rule name='CCIS FreeSWITCH RTP' dir=in action=allow protocol=UDP localport=16384-16484 | Out-Null

& $cli -H 127.0.0.1 -P 8021 -p $eslPassword -x 'reloadxml'
& $cli -H 127.0.0.1 -P 8021 -p $eslPassword -x 'reloadacl'
& $cli -H 127.0.0.1 -P 8021 -p $eslPassword -x 'sofia profile internal restart'
Write-Output 'ENABLE_SOFTPHONE_DONE'
