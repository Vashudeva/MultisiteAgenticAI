<#
.SYNOPSIS
    Commit every change in this repository and push it to GitHub (one step).

.DESCRIPTION
    Started from VS Code with Ctrl+Shift+B (task "Push to GitHub") or from a terminal:
        powershell -ExecutionPolicy Bypass -File tools\push_to_github.ps1 -Message "what changed"
        powershell -ExecutionPolicy Bypass -File tools\push_to_github.ps1 -DryRun     (no commit, no push)

    What it does, in this order:
      1. checks Git, your Git name/e-mail and the GitHub address (origin) and repairs an incomplete address
      2. fetches GitHub (the first time a browser window asks you to sign in; nothing is stored in this folder)
      3. stages all changes and REFUSES to commit data files (.shp .dbf .gpkg .h5 ...), files over 50 MB,
         and anything that looks like a token or private key
      4. commits with your message
      5. brings in newer commits from GitHub (rebase), or joins the two histories the first time
         (on that first join your folder wins wherever a file differs; GitHub's version stays in the history)
      6. pushes to GitHub

    No token, key or password is read, written or stored by this script.
#>
param(
    [string]$Message = '',
    [switch]$DryRun,
    [string]$Remote = 'https://github.com/Vashudeva/MultisiteAgenticAI.git',
    [string]$Branch = 'main'
)

Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

function Say($t)  { Write-Host $t -ForegroundColor Cyan }
function Warn($t) { Write-Host $t -ForegroundColor Yellow }
function Fail($t) { Write-Host ''; Write-Host "STOPPED: $t" -ForegroundColor Red; exit 1 }
# run git, show its output, stop if it fails
function Run { & git @args; if ($LASTEXITCODE -ne 0) { Fail ('git ' + ($args -join ' ') + ' failed (see the message above).') } }
# run git quietly and return its output lines; the caller reads $LASTEXITCODE
function Ask { & git @args 2>$null }

$mailPattern = '^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$'

# 1. Git, identity, remote, branch -------------------------------------------------------------
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Fail 'Git is not installed or not on PATH. Install Git for Windows (https://git-scm.com/download/win), then reopen VS Code.'
}
if (-not (Test-Path -LiteralPath '.git')) { Fail ('This folder is not a git repository: ' + (Get-Location)) }

$name  = ((Ask config user.name)  -join '').Trim()
$email = ((Ask config user.email) -join '').Trim()
if ($email -notmatch $mailPattern) {
    Fail ("Git has no valid e-mail address (user.email is '$email'). Set your name and the e-mail of your GitHub account once:`n" +
          "    git config --global user.name  ""Your Name""`n" +
          "    git config --global user.email ""you@example.com""")
}
if ($name -eq '' -or $name -match '@') {
    Warn "user.name is '$name'. Commits will show this as the author name; set a real name with: git config --global user.name ""Your Name"""
}

$url = ((Ask remote get-url origin) -join '').Trim()
if ($url -eq '') {
    Say "Adding remote origin: $Remote"
    Run remote add origin $Remote
} elseif ($url -notmatch '^(https://github\.com/|git@github\.com:)[^/]+/[^/]+') {
    Warn "Remote origin was '$url' (no repository in it). Setting it to $Remote"
    Run remote set-url origin $Remote
} else {
    $Remote = $url
}

$current = ((Ask branch --show-current) -join '').Trim()
if ($current -ne $Branch) { Fail "You are on branch '$current'; this script pushes '$Branch'. Run: git checkout $Branch" }

# 2. Fetch -----------------------------------------------------------------------------------------
Say 'Contacting GitHub (a browser window may ask you to sign in the first time)...'
& git fetch origin
if ($LASTEXITCODE -ne 0) {
    Fail "Cannot reach $Remote. Check the internet connection, that the repository exists and that you are signed in to the GitHub account that owns it."
}
$remoteRef = "origin/$Branch"
Ask rev-parse --verify -q "refs/remotes/$remoteRef" | Out-Null
$remoteHas = ($LASTEXITCODE -eq 0)

# The first local commit shares no history with GitHub (never pushed): give it your real author if it carries a placeholder e-mail.
$count  = [int](((Ask rev-list --count HEAD) -join '').Trim())
$author = ((Ask log -1 --format=%ae) -join '').Trim()
$unrelated = $true
if ($remoteHas) { Ask merge-base HEAD $remoteRef | Out-Null; $unrelated = ($LASTEXITCODE -ne 0) }
if ($count -eq 1 -and $unrelated -and $author -notmatch $mailPattern) {
    if ($DryRun) {
        Warn "The first commit has the author e-mail '$author'; a real run replaces the author with your Git identity."
    } else {
        Warn "The first commit has the author e-mail '$author'. Replacing the author with your Git identity (the commit was never pushed)."
        Run commit --amend --reset-author --no-edit --only
    }
}

# 3. Stage and check ---------------------------------------------------------------------------------
Run add -A
$changes = @(Ask diff --cached --name-only)
$added   = @(Ask diff --cached --name-only --diff-filter=ACMR)

$blockedName = '\.(shp|shx|dbf|prj|cpg|sbn|sbx|gpkg|h5|gguf|dpapi|pem|pfx|key)$|(^|/)(\.env|bridge_key[^/]*)$'
$bad  = @($added | Where-Object { $_ -match $blockedName })
$big  = @($added | Where-Object { (Test-Path -LiteralPath $_) -and ((Get-Item -LiteralPath $_).Length -gt 50MB) })
$secretPattern = 'eyJ0eX' + 'AiOiJKV1Qi|gh' + 'p_[A-Za-z0-9]{30,}|github_' + 'pat_[A-Za-z0-9_]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----'
$leaks = @(Ask diff --cached --name-only -G $secretPattern)
if ($bad.Count -gt 0 -or $big.Count -gt 0 -or $leaks.Count -gt 0) {
    & git reset -q
    if ($bad.Count   -gt 0) { Warn 'Data or key files must not go to GitHub:';             $bad   | ForEach-Object { Write-Host "    $_" } }
    if ($big.Count   -gt 0) { Warn 'Files over 50 MB (GitHub limit is 100 MB):';           $big   | ForEach-Object { Write-Host "    $_" } }
    if ($leaks.Count -gt 0) { Warn 'These files contain something that looks like a token or private key:'; $leaks | ForEach-Object { Write-Host "    $_" } }
    Fail 'Nothing was committed. Remove the file(s) or add them to .gitignore, then run the task again.'
}

# Report (and stop here for a dry run) ---------------------------------------------------------------
if ($changes.Count -gt 0) {
    Say ("Changes to commit (" + $changes.Count + "):")
    & git diff --cached --name-status
} else {
    Say 'No file changes to commit.'
}
if ($DryRun) {
    & git reset -q
    if ($remoteHas) {
        Ask merge-base HEAD $remoteRef | Out-Null
        if ($LASTEXITCODE -ne 0) { Say 'History: local and GitHub are unrelated; a real run joins them (first synchronisation).' }
        else {
            $behind = [int](((Ask rev-list --count "HEAD..$remoteRef") -join '').Trim())
            $ahead  = [int](((Ask rev-list --count "$remoteRef..HEAD") -join '').Trim())
            Say "History: $ahead commit(s) to push, $behind commit(s) on GitHub not yet here."
        }
    } else {
        Say "GitHub has no branch '$Branch' yet; a real run creates it."
    }
    Say 'Dry run: nothing was committed or pushed.'
    exit 0
}

# 4. Commit ----------------------------------------------------------------------------------------------
if ($changes.Count -gt 0) {
    if ($Message.Trim() -eq '') { $Message = 'Update ' + (Get-Date -Format 'yyyy-MM-dd HH:mm') }
    Run commit -m $Message
}

# 5. Bring in what is on GitHub ------------------------------------------------------------------------
if ($remoteHas) {
    Ask merge-base HEAD $remoteRef | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Warn 'Local and GitHub histories are unrelated (first synchronisation). Joining them; no file is lost.'
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        Run branch "backup-before-join-$stamp"
        $differ = @(Ask diff --ignore-cr-at-eol --name-only --diff-filter=M HEAD $remoteRef)
        if ($differ.Count -gt 0) {
            Warn 'These files differ from the GitHub copy (.cmd files only in line endings). Your folder version is kept; the GitHub version stays in the history:'
            $differ | ForEach-Object { Write-Host "    $_" }
        }
        & git merge $remoteRef --allow-unrelated-histories -X renormalize -X ours -m 'Join local history with GitHub'
        if ($LASTEXITCODE -ne 0) {
            Fail 'The merge needs your decision. In VS Code open Source Control, resolve the files marked C (Accept Current Change keeps your local file), commit, then run the task again.'
        }
    } else {
        $behind = [int](((Ask rev-list --count "HEAD..$remoteRef") -join '').Trim())
        if ($behind -gt 0) {
            Say "GitHub has $behind newer commit(s); placing your commits on top of them."
            & git pull --rebase --autostash origin $Branch
            if ($LASTEXITCODE -ne 0) {
                Fail 'Rebase stopped because of a conflict. Resolve it in VS Code (Source Control), or undo with: git rebase --abort'
            }
        }
    }
}

# 6. Push -------------------------------------------------------------------------------------------------
if ($remoteHas) { $ahead = [int](((Ask rev-list --count "$remoteRef..HEAD") -join '').Trim()) } else { $ahead = 1 }
if ($ahead -eq 0) {
    Say 'Nothing to push: GitHub is already up to date.'
    exit 0
}
& git push -u origin $Branch
if ($LASTEXITCODE -ne 0) {
    Fail 'Push failed. If the message says "rejected", GitHub changed meanwhile: run the task again. If it says authentication failed, sign in to GitHub when asked.'
}

Say ''
Say 'Done. Latest commits:'
& git log --oneline -3
Say ('On GitHub: ' + ($Remote -replace '\.git$', ''))
