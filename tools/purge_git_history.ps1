# tools/purge_git_history.ps1 - IRREVERSIBLE privacy purge of voice-bearing history.
#
# WHAT IT DOES: rewrites EVERY commit to remove the owner's voice reference and all
# generated audio/video/final artifacts (they contain the cloned voice), then
# force-pushes every branch and tag. Copies already fetched by others cannot be
# recalled; GitHub may keep cached views until support purges them.
#
# BEFORE RUNNING (human only, in this order):
#   1. Make the GitHub repository PRIVATE in Settings -> General -> Danger Zone.
#   2. Commit all current work: this script refuses a dirty tree.
#   3. Install git-filter-repo:  python -m pip install git-filter-repo
#   4. Rotate/revoke nothing here - the voice is biometric, not a token.
#
# RUN:
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\purge_git_history.ps1 -Yes
#
# AFTER:
#   - Tell every collaborator to re-clone (old clones still contain the audio).
#   - Ask GitHub Support to purge cached views and any forks of the old history.
param([switch]$Yes)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$paths = @(
    'voice_refs/my_voice.wav',
    'voice_refs/my_voice.m4a',
    'voice_refs/my_voice.mp3',
    'audio',
    'videos',
    'output'
)

if (-not $Yes) {
    Write-Host 'DRY RUN - nothing changed. This will rewrite history and force-push:'
    Write-Host ('  git filter-repo --force --invert-paths ' + (($paths | ForEach-Object { '--path ' + $_ }) -join ' '))
    Write-Host 'Re-run with -Yes only after the repository is PRIVATE and the tree is committed.'
    Write-Host 'Exit code 2 = dry run (nothing changed); 0 = purge done.'
    exit 2
}

# Untracked файли (TASK_SPEC, тести, локальнi артефакти) не входять у filter-repo i не
# мають блокувати purge — перевіряємо лише відстежуванi.
if (git status --porcelain --untracked-files=no) {
    throw 'working tree is dirty (tracked changes) - commit or stash first (filter-repo needs a clean tree)'
}

$remote = (git remote get-url origin 2>$null)
if (-not $remote) { throw 'origin remote is missing' }

$filterRepo = Get-Command git-filter-repo -ErrorAction SilentlyContinue
if (-not $filterRepo) {
    throw 'git-filter-repo not found. Install it first: python -m pip install git-filter-repo'
}

Write-Host 'Rewriting history...'
$argsList = @('filter-repo', '--force', '--invert-paths')
foreach ($p in $paths) { $argsList += @('--path', $p) }
& git @argsList
if ($LASTEXITCODE -ne 0) { throw "git filter-repo failed with exit $LASTEXITCODE" }

# filter-repo drops origin on purpose; put it back before force-pushing.
if (-not (git remote get-url origin 2>$null)) {
    git remote add origin $remote
}

# git filter-repo переписує ЛИШЕ локальнi гілки: 'push --all' не торкнеться remote-only
# гілок (яких немає локально). Вони залишаться зі старою, непургованою історією голосу.
$remoteOnly = @()
foreach ($r in (git for-each-ref --format='%(refname)' refs/remotes/origin)) {
    if (-not $r) { continue }
    $b = $r -replace '^refs/remotes/origin/', ''
    if ($b -eq 'HEAD') { continue }
    git show-ref --verify --quiet ('refs/heads/' + $b)
    if ($LASTEXITCODE -ne 0) { $remoteOnly += $b }
}
if ($remoteOnly.Count -gt 0) {
    Write-Host 'WARNING: remote-only branches exist that --all will NOT rewrite:'
    foreach ($b in $remoteOnly) { Write-Host ('  origin/' + $b) }
    Write-Host 'Delete or rewrite them separately, or wait for GitHub Support to purge the old history.'
}

Write-Host 'Force-pushing rewritten history...'
git push --force --all
if ($LASTEXITCODE -ne 0) { throw "git push --force --all failed with exit $LASTEXITCODE" }
git push --force --tags
if ($LASTEXITCODE -ne 0) { throw "git push --force --tags failed with exit $LASTEXITCODE" }

Write-Host 'DONE. Old clones still contain the removed audio; tell collaborators to re-clone.'
Write-Host 'Ask GitHub Support to purge cached views and forks of the old history.'
