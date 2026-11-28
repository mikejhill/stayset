# Apply Copilot+ AI-Off to a Machine

Use this procedure to turn off the Copilot+ PC AI features on a real machine
with the `copilot-plus-ai-off` preset. It applies to any Copilot+ PC running
Windows 11 24H2 or later.

## Before You Start

| Item | Requirement |
| --- | --- |
| Account | Your normal account, which must be a local administrator |
| Shells | One normal PowerShell and one elevated PowerShell (Run as administrator) |
| Tools | `uv` and `git` on `PATH` |
| Code | A clone of this repository, for example `%USERPROFILE%\src\stayset` |
| Backup folder | A folder you keep, for example `%USERPROFILE%\Backups`. Set it once with `$env:STAYSET_BACKUP_DIR` or `backup_dir` in the config so Stayset's own backups and clean-up quarantine go there too. |

What the preset changes:

| Setting | Target | Value |
| --- | --- | --- |
| `ai.settings_agent_disabled` | `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsAI\DisableSettingsAgent` | 1 |
| `ai.click_to_do_disabled` | `...\WindowsAI\DisableClickToDo` | 1 |
| `ai.recall_allowed` | `...\WindowsAI\AllowRecallEnablement` | 0 |
| `privacy.recall_disabled` | `...\WindowsAI\DisableAIDataAnalysis` | 1 |
| `ai.semantic_indexing` (undocumented) | `HKLM\SOFTWARE\Microsoft\Windows Search\SemanticIndexer\EnableSemanticIndexing` | 0 |
| `privacy.copilot_disabled` | `HKCU\Software\Policies\Microsoft\Windows\WindowsCopilot\TurnOffWindowsCopilot` | 1 |
| `ai.copilot_available` (undocumented) | `HKCU\Software\Microsoft\Windows\Shell\Copilot\IsCopilotAvailable` | 0 |
| `start.web_search_disabled` | `HKCU\Software\Policies\Microsoft\Windows\Explorer\DisableSearchBoxSuggestions` | 1 |
| `search.bing_in_start` | `HKCU\Software\Microsoft\Windows\CurrentVersion\Search\BingSearchEnabled` | 0 |
| `search.cloud_content_microsoft_account` | `HKCU\...\CurrentVersion\SearchSettings\IsMSACloudSearchEnabled` | 0 |
| `search.cloud_content_work_account` | `HKCU\...\CurrentVersion\SearchSettings\IsAADCloudSearchEnabled` | 0 |
| `search.device_history` | `HKCU\...\CurrentVersion\SearchSettings\IsDeviceSearchHistoryEnabled` | 0 |
| `ai.bing_search_app` (no undo) | AppX package `Microsoft.BingSearch`, current user | removed |

After the repair, Stayset stops the `ClickToDo` process and restarts the
`WSearch` service. It does not touch Windows AI component packages or the
`WSAIFabricSvc` service.

> **Warning:** Removing `Microsoft.BingSearch` cannot be undone by Stayset.
> To get it back, reinstall it from the Microsoft Store. Setting
> `AllowRecallEnablement` to 0 can make Windows remove the Recall feature
> files; turning Recall back on later needs a restart and a re-download.

## Procedure

1. In the **normal** PowerShell, install Stayset for your user:

   ```powershell
   git clone https://github.com/mikejhill/stayset "$env:USERPROFILE\src\stayset"
   uv tool install --force --reinstall "$env:USERPROFILE\src\stayset"
   stayset --version
   ```

   Expected: a version number. If `stayset` is not found, run
   `uv tool update-shell`, open a new shell, and retry.

2. In the **normal** PowerShell, add the preset to this machine's config. This
   writes the config file only; nothing on the machine changes:

   ```powershell
   stayset preset show copilot-plus-ai-off
   stayset preset add copilot-plus-ai-off
   ```

   Expected: `Added 13 value(s) from copilot-plus-ai-off.`

3. In the **elevated** PowerShell, back up every affected key and the package
   state:

   ```powershell
   $backup = "$env:USERPROFILE\Backups\$(Get-Date -Format yyyy-MM-dd)-ai-features-backup"
   New-Item -ItemType Directory -Force $backup | Out-Null
   $keys = [ordered]@{
       'hklm-windowsai'      = 'HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsAI'
       'hklm-semanticindexer' = 'HKLM\SOFTWARE\Microsoft\Windows Search\SemanticIndexer'
       'hkcu-windowscopilot' = 'HKCU\Software\Policies\Microsoft\Windows\WindowsCopilot'
       'hkcu-shell-copilot'  = 'HKCU\Software\Microsoft\Windows\Shell\Copilot'
       'hkcu-explorer-policy' = 'HKCU\Software\Policies\Microsoft\Windows\Explorer'
       'hkcu-search'         = 'HKCU\Software\Microsoft\Windows\CurrentVersion\Search'
       'hkcu-searchsettings' = 'HKCU\Software\Microsoft\Windows\CurrentVersion\SearchSettings'
   }
   foreach ($entry in $keys.GetEnumerator()) {
       if (Test-Path "Registry::$($entry.Value)") {
           reg export $entry.Value (Join-Path $backup "$($entry.Key).reg") /y | Out-Null
       } else {
           "absent" | Set-Content (Join-Path $backup "$($entry.Key).absent.txt")
       }
   }
   Get-AppxPackage -Name Microsoft.BingSearch | Format-List * | Out-File (Join-Path $backup 'bingsearch-package.txt')
   Get-ChildItem $backup
   ```

   Expected: one `.reg` or `.absent.txt` file per key, plus
   `bingsearch-package.txt`. Stop here if `reg export` reports an error.

4. In the **elevated** PowerShell, preview the changes:

   ```powershell
   stayset doctor --check
   ```

   Expected: exit code 3, up to 13 `drifted` lines (settings that are already
   off show `compliant`), a "cannot be undone" note on `ai.bing_search_app`,
   and two `Will ...` lines for ClickToDo and WSearch. Stop if any line says
   `failed` or `unsupported`, and send the output for review.

5. In the **elevated** PowerShell, apply:

   ```powershell
   stayset doctor
   ```

   Expected: every line `fixed` or `compliant`, `Done: stop the ClickToDo
   process`, `Done: restart the WSearch service`, and `To finish: restart
   Windows.`

6. Restart Windows (a sign-out is enough if `ai.recall_allowed` was already
   compliant).

7. After signing in, in the **elevated** PowerShell, verify:

   ```powershell
   stayset doctor --check
   ```

   Expected: exit code 0 and every line `compliant`. Then check the effects:

   ```powershell
   Get-Process ClickToDo -ErrorAction SilentlyContinue
   '{0:N0} MB' -f ((Get-Process WorkloadsSessionHost -ErrorAction SilentlyContinue | Measure-Object WorkingSet64 -Sum).Sum / 1MB)
   ```

   Expected: no ClickToDo process, and `WorkloadsSessionHost` using less
   memory than before the change. In Settings, the search box no longer
   shows the "Try '…'" agent hint, and Win+click no longer opens Click to Do.
   Note whether Start and Settings search feel faster.

8. Optional: keep the settings applied after Windows Update. Updates can reset
   `EnableSemanticIndexing` and reinstall the Bing Search app, which the next
   run reports as drift and repairs:

   ```powershell
   stayset schedule install --trigger logon
   ```

## Recovery

| To undo | Do this |
| --- | --- |
| Everything except the Bing Search app | Elevated: `stayset undo`. It reports `ai.bing_search_app` as failed with the Store instruction; every registry value returns to its earlier state. |
| One registry key from the backup | Elevated: `reg import "<backup>\<name>.reg"` |
| The Bing Search app | Reinstall it from the Microsoft Store |
| Stop managing the values | `stayset unset <id> ...`; the machine is left as it is |
