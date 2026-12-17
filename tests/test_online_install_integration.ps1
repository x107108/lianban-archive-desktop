# Requires a previously downloaded official release ZIP. All fixtures stay in .build.
# No fixture is uploaded or used by ordinary installations.
param([Parameter(Mandatory=$true)][string]$ReleaseZip,[int]$WebsitePort=18769)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '..\install-online.ps1')
Add-Type -AssemblyName System.IO.Compression,System.IO.Compression.FileSystem
$integrationRoot=Join-Path $PSScriptRoot ('..\.build\oi-'+[guid]::NewGuid().ToString('N').Substring(0,8))
$integrationBase=Join-Path $integrationRoot 'my app'
[void][IO.Directory]::CreateDirectory($integrationRoot)
$ReleaseZip=[IO.Path]::GetFullPath($ReleaseZip)
$sourceArchive=[IO.Compression.ZipFile]::OpenRead($ReleaseZip)
try {
    $versionEntry=$sourceArchive.GetEntry('lianban-archive-desktop/VERSION.json')
    $reader=[IO.StreamReader]::new($versionEntry.Open())
    try { $sourceVersion=($reader.ReadToEnd()|ConvertFrom-Json).version } finally { $reader.Dispose() }
} finally { $sourceArchive.Dispose() }
$nextRevision=(Get-LianbanVersion $sourceVersion).Revision+1
$intermediateVersion=$sourceVersion.Substring(0,10)+'.'+$nextRevision
$nextVersion=$sourceVersion.Substring(0,10)+'.'+($nextRevision+1)
$brokenVersion=$sourceVersion.Substring(0,10)+'.'+($nextRevision+2)
$officialLatestChecksum='https://github.com/x107108/lianban-archive-desktop/releases/latest/download/SHA256SUMS.txt'
$releaseAssets=@{}
$downloadedAssets=[Collections.Generic.List[string]]::new()
$checks=0
function Assert-Integration([bool]$Condition,[string]$Message) {
    if (-not $Condition) { throw $Message }
    $script:checks++
}
function Set-Fixture([string]$Path,[string]$Version,[switch]$BadHash) {
    $filename='lianban-archive-desktop-v'+$Version+'.zip'
    $url='https://github.com/x107108/lianban-archive-desktop/releases/download/v'+$Version+'/'+$filename
    $script:releaseAssets[$url]=$Path
    $sha256=Get-LianbanHash $Path
    if ($BadHash) { $sha256='0'*64 }
    $script:latestChecksum=$sha256+'  '+$filename
}
function Save-LianbanDownload([string]$Url,[string]$Destination) {
    if ($Url -eq $script:officialLatestChecksum) {
        [IO.File]::WriteAllText($Destination,$script:latestChecksum,[Text.Encoding]::ASCII)
        return
    }
    if (-not $script:releaseAssets.ContainsKey($Url)) { throw ('Unexpected download: '+$Url) }
    $script:downloadedAssets.Add($Url)
    [IO.File]::Copy($script:releaseAssets[$Url],$Destination)
}
function New-ReleaseFixture([string]$Version,[switch]$BrokenStart) {
    $stage=Join-Path $integrationRoot ('fixture-'+$Version)
    [IO.Compression.ZipFile]::ExtractToDirectory($ReleaseZip,$stage)
    $project=Join-Path $stage 'lianban-archive-desktop'
    [IO.File]::WriteAllText((Join-Path $project 'VERSION.json'),('{"version":"'+$Version+'"}'),[Text.UTF8Encoding]::new($false))
    $bundlePath=Join-Path $project 'BUNDLE.json'
    $bundle=Get-Content -LiteralPath $bundlePath -Raw -Encoding UTF8|ConvertFrom-Json
    $bundle.id='integration-'+[guid]::NewGuid().ToString('N')
    $bundle.sha256.PSObject.Properties['VERSION.json'].Value=Get-LianbanHash (Join-Path $project 'VERSION.json')
    if ($BrokenStart) {
        [IO.File]::WriteAllText((Join-Path $project 'desktop.py'),"raise RuntimeError('intentional isolated integration fixture failure')`n")
        $bundle.sha256.PSObject.Properties['desktop.py'].Value=Get-LianbanHash (Join-Path $project 'desktop.py')
    }
    [IO.File]::WriteAllText($bundlePath,($bundle|ConvertTo-Json -Depth 10),[Text.UTF8Encoding]::new($false))
    $zip=Join-Path $integrationRoot ('release-'+$Version+'.zip')
    $archive=[IO.Compression.ZipFile]::Open($zip,[IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach($file in [IO.Directory]::EnumerateFiles($project,'*',[IO.SearchOption]::AllDirectories)) {
            $entryName='lianban-archive-desktop/'+$file.Substring($project.Length+1).Replace('\','/')
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,$file,$entryName,[IO.Compression.CompressionLevel]::Fastest)
        }
    } finally { $archive.Dispose() }
    return $zip
}
function Assert-PersonalData([string]$Url,[string]$Code) {
    $note=Invoke-RestMethod ($Url+'/api/stock-note?code='+$Code)
    $tags=Invoke-RestMethod ($Url+'/api/stock-tags?code='+$Code)
    $blacklist=Invoke-RestMethod ($Url+'/api/blacklist')
    Assert-Integration ($note.content -eq 'online installer integration note') 'Personal note was lost.'
    Assert-Integration ($tags.tags -contains 'installer test tag') 'Personal tags were lost.'
    Assert-Integration (@($blacklist.rows|Where-Object code -eq $Code).Count -eq 1) 'Blacklist membership was lost.'
    if ($metadata.capabilities.personal_preferences) {
        $preferences=Invoke-RestMethod ($Url+'/api/settings/preferences')
        Assert-Integration ($preferences.values.relation_height -eq 930) 'Saved display preferences were lost.'
    }
}

try {
    Set-Fixture $ReleaseZip $sourceVersion
    $first=Install-LianbanOnline -InstallDir $integrationBase -NoBrowser -Port $WebsitePort
    Assert-Integration (-not $first.Reused) 'First install was not fresh.'
    Assert-Integration ($first.Website -ne '') 'First install did not return a live website.'
    $metadata=Invoke-RestMethod ($first.Website+'/api/meta')
    if ($metadata.capabilities.personal_preferences) {
        $preferencesUrl=$first.Website+'/api/settings/preferences'
        $preferences=Invoke-RestMethod $preferencesUrl
        $body=@{storage_id=$preferences.storage_id;values=@{relation_height=930}}|ConvertTo-Json
        $null=Invoke-RestMethod $preferencesUrl -Method Post -ContentType 'application/json; charset=utf-8' -Body $body
    }
    $day=Invoke-RestMethod ($first.Website+'/api/date?date='+$metadata.latest_date)
    $code=$day.rows[0].code
    $tag=Invoke-RestMethod ($first.Website+'/api/stock-tags?code='+$code)
    $note=Invoke-RestMethod ($first.Website+'/api/stock-note?code='+$code)
    $archiveHeaders=@{}
    if ($metadata.PSObject.Properties['storage_id']) { $archiveHeaders['X-Archive-Id']=$metadata.storage_id }
    $null=Invoke-RestMethod ($first.Website+'/api/stock-tags') -Method Post -Headers $archiveHeaders -ContentType 'application/json' -Body (@{code=$code;tags=@('installer test tag');revision=$tag.revision}|ConvertTo-Json)
    $null=Invoke-RestMethod ($first.Website+'/api/stock-note') -Method Post -Headers $archiveHeaders -ContentType 'application/json' -Body (@{code=$code;content='online installer integration note';revision=$note.revision}|ConvertTo-Json)
    $null=Invoke-RestMethod ($first.Website+'/api/blacklist') -Method Post -ContentType 'application/json' -Body (@{code=$code;action='add'}|ConvertTo-Json)
    $repeat=Install-LianbanOnline -InstallDir $integrationBase -NoBrowser -Port $WebsitePort
    Assert-Integration ($repeat.Reused -and $repeat.InstallFolder -eq $first.InstallFolder) 'Repeat install must reuse the same copy.'
    Assert-PersonalData $repeat.Website $code

    $intermediateZip=New-ReleaseFixture $intermediateVersion
    Set-Fixture $intermediateZip $intermediateVersion
    Assert-Integration ((Get-LianbanRelease $integrationRoot).Version -eq $intermediateVersion) 'The intermediate release did not become latest.'
    $newZip=New-ReleaseFixture $nextVersion
    Set-Fixture $newZip $nextVersion
    $upgraded=Install-LianbanOnline -InstallDir $integrationBase -NoBrowser -Port $WebsitePort
    Assert-Integration ($upgraded.Version -eq $nextVersion -and $upgraded.InstallFolder -ne $first.InstallFolder) 'Upgrade did not install the latest release directly.'
    Assert-Integration (-not @($downloadedAssets | Where-Object { $_.Contains('/v'+$intermediateVersion+'/') }).Count) 'Upgrade downloaded the intermediate release.'
    Assert-Integration ((Invoke-RestMethod ($upgraded.Website+'/__desktop__/updates')).current_version -eq $nextVersion) 'The installed service did not start on the latest release.'
    Assert-PersonalData $upgraded.Website $code
    Assert-Integration (Test-Path -LiteralPath (Join-Path $first.InstallFolder 'data\archive.sqlite3')) 'Previous database was removed.'
    Assert-Integration (@(Get-ChildItem -LiteralPath (Join-Path $integrationBase 'backups') -Filter '*.sqlite3').Count -gt 0) 'No consistent database snapshot was retained.'

    Set-Fixture $newZip $brokenVersion -BadHash
    $rejected=$false
    try { Install-LianbanOnline -InstallDir $integrationBase -NoBrowser -Port $WebsitePort|Out-Null } catch { $rejected=$true }
    Assert-Integration $rejected 'Corrupt ZIP was not rejected.'
    Assert-Integration ((Get-LianbanActive $integrationBase).Root -eq $upgraded.InstallFolder) 'Bad download changed the active version.'
    Assert-PersonalData $upgraded.Website $code

    $brokenZip=New-ReleaseFixture $brokenVersion -BrokenStart
    Set-Fixture $brokenZip $brokenVersion
    $rejected=$false
    try { Install-LianbanOnline -InstallDir $integrationBase -NoBrowser -Port $WebsitePort|Out-Null } catch { $rejected=$true }
    Assert-Integration $rejected 'The intentionally broken startup was not detected.'
    $restored=Get-LianbanActive $integrationBase
    Assert-Integration ($restored.Root -eq $upgraded.InstallFolder) 'Failed startup replaced the active version.'
    $session=Get-LianbanSession $restored.Root
    Assert-Integration ($null -ne $session) 'Previous running version was not restarted after failure.'
    Assert-PersonalData $session.Url $code
    Write-Host ('PASS: '+$checks+' end-to-end checks for fresh install, reuse, personal-data upgrade, corrupt download and failed-start recovery.')
} finally {
    if (Test-Path -LiteralPath (Join-Path $integrationBase 'active-install.json')) {
        $active=Get-LianbanActive $integrationBase
        Invoke-LianbanLauncher $active.Root 'stop'
    }
}
