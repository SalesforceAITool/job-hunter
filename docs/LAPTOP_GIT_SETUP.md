# One-time: let the Dell laptop update Job Hunter from GitHub by itself

Job Hunter pulls fixes from GitHub every hour (jh/selfupdate.py), but only when its folder is a git checkout.
The daily report shows `"git_checkout":true` or `false` in its last line (`JH-HEALTH`).

## Check (10 seconds)
Open the Job Hunter folder in File Explorer → View → Show → Hidden items. A folder named `.git` = already set up.

## Set up (only if there is no `.git` folder)
Open PowerShell **in the Job Hunter folder** (Shift + right-click inside the folder → "Open PowerShell window here"):

```powershell
winget install --id Git.Git -e --accept-source-agreements --accept-package-agreements
```

Close and reopen PowerShell in the same folder, then:

```powershell
git init
git remote add origin https://github.com/SalesforceAITool/job-hunter.git
git fetch origin main
git reset --hard origin/main
git branch -M main
git branch -u origin/main
```

Your data (database, settings, resumes) lives in the `data` folder, which git never touches. Code files are replaced
with the latest from GitHub. Job Hunter restarts into the new build by itself within a minute.
