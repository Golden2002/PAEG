#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('ModelScope','Pages')][string]$Target,
    [Parameter(Mandatory)][string]$SecretDirectory,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [ValidatePattern('^[a-z0-9][a-z0-9-]{0,57}$')][string]$ProjectName,
    [string]$WranglerCli,
    [switch]$CreateProject
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$base = 'https://github.com/Golden2002/PAEG/releases/download/v1.4.0'
$github = 'https://github.com/Golden2002/PAEG.git'
$studio = 'https://www.modelscope.cn/studios/Golden2002/Emile_Novis.git'
$master = 'e22e13940ec80b612dfb729035566df641c6383a'
$main = '4b4a16f593046dd5822ad19c6088081597a9302d'
$tag = 'refs/tags/v1.4.0'
$release = 'refs/heads/modelscope-release'

function Read-Value([string]$Name) {
    $value = [IO.File]::ReadAllText((Join-Path $secrets "$Name.txt")).Trim()
    $value = $value -replace '^[A-Za-z_][A-Za-z0-9_]*[ \t]*=[ \t]*(?=[^=\s])', ''
    if (!$value -or $value -match '[\s\x00-\x1f]') { throw 'Invalid value' }
    return $value
}

# Pass credentials only to the relevant child via its private environment.
function Invoke-Tool([string]$Exe, [string[]]$Arguments, [hashtable]$Vars = @{}) {
    $info = [Diagnostics.ProcessStartInfo]::new($Exe)
    $info.WorkingDirectory = $work
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $info.RedirectStandardError = $true
    $info.Environment.Clear()
    foreach ($key in 'PATH','SystemRoot','WINDIR','ComSpec','PATHEXT','SystemDrive') {
        $info.Environment[$key] = [Environment]::GetEnvironmentVariable($key)
    }
    foreach ($key in 'HOME','USERPROFILE','TEMP','TMP','TMPDIR','APPDATA','LOCALAPPDATA','XDG_CONFIG_HOME') {
        $info.Environment[$key] = $work
    }
    $info.Environment['GIT_CONFIG_NOSYSTEM'] = '1'
    $info.Environment['GIT_TERMINAL_PROMPT'] = '0'

    foreach ($key in $Vars.Keys) { $info.Environment[$key] = $Vars[$key] }
    foreach ($arg in $Arguments) { $info.ArgumentList.Add($arg) }
    $proc = [Diagnostics.Process]::Start($info)
    try {
        $output = $proc.StandardOutput.ReadToEndAsync()
        $errors = $proc.StandardError.ReadToEndAsync()
        $proc.WaitForExit()
        if ($proc.ExitCode) { throw 'Tool failed' }
        return $output.Result.Trim()
    } finally { $proc.Dispose() }
}

function Publish-Studio {
    $git = (Get-Command git -CommandType Application | Select-Object -First 1).Source
    $options = @('-c','http.followRedirects=false')
    if ($IsWindows) { $options += @('-c','http.sslBackend=schannel') }
    function Run-Git { Invoke-Tool $git ($options + $args) }
    function Run-Studio { Invoke-Tool $git ($options + $args) $auth }
    $script:step = '核对 GitHub 标签和魔搭分支历史'
    $null = Run-Git init --bare --template=
    $remoteTag = Run-Git ls-remote --refs $github $tag
    $key = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("oauth2:$(Read-Value ModelScope_KEY)"))
    $auth = @{ GIT_CONFIG_COUNT='1'; GIT_CONFIG_KEY_0="http.$studio.extraHeader"; GIT_CONFIG_VALUE_0="Authorization: Basic $key" }
    $null = Run-Studio fetch --no-tags $studio 'refs/heads/master:refs/old/master' 'refs/heads/main:refs/old/main'
    $null = Run-Git bundle verify $asset
    $null = Run-Git fetch --no-tags $asset "${release}:$release" "${tag}:$tag"
    $tagId = Run-Git rev-parse $tag
    $commit = Run-Git rev-parse "$tag^{commit}"
    $merge = Run-Git rev-parse $release
    $parents = (Run-Git show -s '--format=%P' $release).Split(' ')
    if ($remoteTag -cne "$tagId`t$tag" -or $parents.Count -ne 2 -or
        $commit -notin $parents -or $master -notin $parents -or
        (Run-Git rev-parse "$release^{tree}") -ne (Run-Git rev-parse "$tag^{tree}")) { throw 'Unexpected release' }
    $null = Run-Git merge-base --is-ancestor $main $merge
    if ((Run-Git rev-parse refs/old/master) -notin @($master,$merge) -or
        (Run-Git rev-parse refs/old/main) -notin @($main,$merge)) { throw 'Unexpected heads' }
    $script:step = '检查魔搭标签并执行非强制推送'
    $existing = Run-Studio ls-remote --refs $studio $tag
    if ($existing -and $existing -cne $remoteTag) { throw 'Tag conflict' }
    $null = Run-Studio push $studio "${release}:refs/heads/master" "${release}:refs/heads/main" "${tag}:$tag"
    $script:step = '回读魔搭 master、main 和标签'
    $refs = (Run-Studio ls-remote --refs $studio refs/heads/master refs/heads/main $tag) -split '\r?\n'
    foreach ($ref in "$merge`trefs/heads/master","$merge`trefs/heads/main",$remoteTag) {
        if ($ref -cnotin $refs) { throw 'Reference mismatch' }
    }
    Write-Output "魔搭双分支已核验 $merge，v1.4.0 对应 $commit。应用构建与运行状态需另行检查。"
}

function Publish-Pages {
    if ($ProjectName -eq 'paeg-teaching-lab') {
        throw '生产课堂需使用 --live 构建。请按 memo/024 发布操作，避免静态包覆盖真实课堂。'
    }
    $script:step = '核对 Wrangler、ZIP 和 Cloudflare 配置'
    $node = (Get-Command node -CommandType Application | Select-Object -First 1).Source
    $cli = (Get-Item -LiteralPath $WranglerCli).FullName
    if ([IO.Path]::GetFileName($cli) -ne 'wrangler.js') { throw 'Expected wrangler.js' }
    $site = Join-Path $work 'site'
    [IO.Compression.ZipFile]::ExtractToDirectory($asset,$site)
    $trial = Join-Path $site 'trial.js'
    if (!(Test-Path -LiteralPath $trial -PathType Leaf) -or
        !(Test-Path -LiteralPath (Join-Path $site 'index.html') -PathType Leaf) -or
        (Test-Path -LiteralPath (Join-Path $site '_worker.js'))) { throw 'Unexpected ZIP' }
    $account = Read-Value cloudflare_account_id
    if ($account -notmatch '^[a-f0-9]{32}$') { throw 'Invalid account ID' }
    $vars = @{ CLOUDFLARE_ACCOUNT_ID=$account; CLOUDFLARE_API_TOKEN=(Read-Value cloudflare_api_token)
        CI='true'; WRANGLER_SEND_METRICS='false'; WRANGLER_LOG='none'
        WRANGLER_LOG_SANITIZE='true'; WRANGLER_LOG_PATH=(Join-Path $work 'wrangler.log') }
    if ($CreateProject) {
        $script:step = '创建指定的 Pages 项目'
        $null = Invoke-Tool $node @($cli,'pages','project','create',$ProjectName,'--production-branch=main') $vars
    }
    $script:step = '检查 Pages 项目及生产分支'
    $url = "https://api.cloudflare.com/client/v4/accounts/$account/pages/projects/$ProjectName"
    $project = Invoke-RestMethod -Verbose:$false -Debug:$false -Uri $url -Headers @{Authorization="Bearer $($vars.CLOUDFLARE_API_TOKEN)"} -MaximumRedirection 0 -TimeoutSec 60
    $domain = $project.result.subdomain
    if (!$project.success -or $project.result.production_branch -cne 'main' -or
        $domain -notmatch '^[a-z0-9-]+\.pages\.dev$') { throw 'Unexpected project' }
    $script:step = '发布 Pages 静态体验页'
    $null = Invoke-Tool $node @($cli,'pages','deploy',$site,"--project-name=$ProjectName",'--branch=main') $vars
    $script:step = '核对 Pages 线上 trial.js，若尚未生效请在控制台确认'
    $check = Join-Path $work 'published.js'
    foreach ($attempt in 1..8) {
        try {
            Invoke-WebRequest "https://$domain/trial.js?paeg=v1.4.0-$attempt" -OutFile $check -TimeoutSec 15 -MaximumRedirection 0
            if ((Get-FileHash -LiteralPath $check).Hash -eq (Get-FileHash -LiteralPath $trial).Hash) {
                Write-Output "Pages 已提交并核对公开 trial.js https://$domain/"
                return
            }
        } catch { }
        Start-Sleep -Seconds 4
    }
    throw 'Public asset not verified'
}

$root = (Get-Item -LiteralPath $WorkDirectory).FullName
$secrets = (Get-Item -LiteralPath $SecretDirectory).FullName
if ($IsWindows -and ($root -notmatch '^[A-Z]:\\' -or $root.StartsWith($env:SystemDrive,[StringComparison]::OrdinalIgnoreCase))) {
    throw '请指定非系统盘的本地工作目录。'
}
if ($Target -eq 'Pages' -and (!$ProjectName -or !$WranglerCli)) { throw 'Pages 需要 -ProjectName 和 -WranglerCli。' }
$work = Join-Path $root ("paeg-" + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $work
try {
    $step = '下载 GitHub Release 附件并核对 SHA-256'
    $file = if ($Target -eq 'Pages') { 'paeg-v1.4.0-pages.zip' } else { 'paeg-v1.4.0-modelscope.bundle' }
    $asset = Join-Path $work $file
    $sums = Join-Path $work 'SHA256SUMS'
    Invoke-WebRequest "$base/SHA256SUMS" -OutFile $sums -TimeoutSec 90
    $pattern = '^([a-fA-F0-9]{64})\s+\*?(?:\./)?' + [regex]::Escape($file) + '$'
    $rows = @(Get-Content -LiteralPath $sums | Where-Object { $_ -cmatch $pattern })
    if ($rows.Count -ne 1) { throw 'Missing or ambiguous checksum' }
    Invoke-WebRequest "$base/$file" -OutFile $asset -TimeoutSec 1800
    if ((Get-FileHash -LiteralPath $asset).Hash -ne $rows[0].Substring(0,64)) { throw 'Digest mismatch' }
    if ($Target -eq 'Pages') { Publish-Pages } else { Publish-Studio }
} catch {
    throw "未完成「$step」。请检查网络、授权、发布版本及远端状态，确认后再重试。"
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force
}
