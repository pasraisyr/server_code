# MoM Teams Import: Setup Manual

How to connect Microsoft Teams to the PTPTN minutes system (MoM), so that meeting recordings are collected and turned into draft minutes automatically.

- **System:** https://ai2.ptptn.gov.my/mom/ (PTPTN network only)
- **Server:** ptgpu2 (`aigpu2-devp`), service `mom-graph`
- **Version:** 29 December 2026

## 1. How it works

1. An organiser holds a Teams meeting and records it.
2. Every 5 minutes, MoM checks each listed organiser for new, finished recordings.
3. MoM downloads the recording, the meeting subject and times, the attendance report and, if there is one, the Teams transcript.
4. MoM transcribes the recording and drafts the minutes on PTPTN's own server.
5. The chosen MoM user reviews the draft and downloads the Word file.

### Who does what

| Role | Does | Section |
|---|---|---|
| Microsoft 365 administrator | Registers the app, grants access to organisers, turns on recording | 2, 3 |
| Server administrator | Stores the credentials on ptgpu2 and starts the service | 4 |
| MoM administrator (*Pentadbir*) | Adds organisers in MoM | 5 |
| Organiser and secretary | Records the meeting, reviews the minutes | 6 |

**Only adding a new organiser?** Do sections 3.1, 3.2 and 5. The one-time setup in sections 2 and 4 is already in place on ptgpu2.

## 2. Register the app in Microsoft Entra (one time)

You need an administrator account that can register apps and grant admin consent, such as Global Administrator.

> **Already done at PTPTN.** The app in use is `PTPTN-AI-Devp`. Follow this section only to replace it or to set up another environment.

### 2.1 Create the app

1. Open https://entra.microsoft.com and go to **App registrations** > **New registration**.
2. Enter a name and choose accounts in **this organization only**. No redirect URI is needed.
3. Select **Register**.
4. From the **Overview** page, note the **Application (client) ID** and the **Directory (tenant) ID**.

### 2.2 Add permissions

1. Go to **API permissions** > **Add a permission** > **Microsoft Graph** > **Application permissions**. Do not choose *Delegated permissions*.
2. Add these five permissions:

| Permission | Used for |
|---|---|
| `OnlineMeetings.Read.All` | Meeting subject and times |
| `OnlineMeetingRecording.Read.All` | Finding and downloading recordings |
| `OnlineMeetingTranscript.Read.All` | Teams transcript, used to name speakers |
| `OnlineMeetingArtifact.Read.All` | Attendance report |
| `User.Read.All` | Looking up the organiser |

3. Select **Grant admin consent** and confirm. Every permission must show **Granted**.

### 2.3 Create a client secret

1. Go to **Certificates & secrets** > **Client secrets** > **New client secret**.
2. Enter a description and an expiry. The maximum is 24 months; Microsoft recommends less than 12.
3. Select **Add** and copy the **Value** immediately. It is never shown again. Copy the *Value*, not the *Secret ID*.
4. Put the expiry date in the team calendar with a reminder one month before. **Imports stop when the secret expires.**

MoM currently signs in with a client secret only. It does not support certificates.

### 2.4 Hand over the credentials

Give the server administrator the tenant ID, client ID and secret value through an approved secure channel. Do not send the secret by ordinary email or chat.

## 3. Allow access to organisers in Teams

Permissions alone are not enough. Each organiser must also be covered by a Teams **application access policy**.

### 3.1 Grant the policy

In PowerShell, signed in as a Teams administrator:

```powershell
Install-Module MicrosoftTeams      # first time only
Connect-MicrosoftTeams
```

Check whether the policy already exists:

```powershell
Get-CsApplicationAccessPolicy | Format-List Identity, AppIds
```

If no policy lists the app's client ID, create one:

```powershell
New-CsApplicationAccessPolicy -Identity "PTPTN-MoM-Policy" `
  -AppIds "<client-id>" -Description "MoM app reads meeting recordings"
```

Grant it to each organiser. If your policy has a different name, use that name:

```powershell
Grant-CsApplicationAccessPolicy -PolicyName "PTPTN-MoM-Policy" `
  -Identity "nama@ptptn.gov.my"
```

Check the result:

```powershell
Get-CsOnlineUser -Identity "nama@ptptn.gov.my" |
  Format-List ApplicationAccessPolicy
```

> **Allow time for this to take effect.** At PTPTN it took about 80 minutes. Until then, MoM shows a `403` error for the organiser. This clears by itself.

Grant the policy only to organisers whose meetings should go into MoM. Granting it to the whole organisation (`-Global`) would let the app read everyone's meeting recordings.

### 3.2 Turn on recording

1. Open the Teams admin center and go to **Meetings** > **Meeting policies**.
2. Open the policy that applies to the organisers.
3. Turn **Meeting recording** on.
4. Turn **Transcription** on (recommended). MoM uses the Teams transcript to put real names on speakers.
5. Select **Save**.

Organisers also need enough free OneDrive space, because Teams stores their recordings there.

## 4. Set up the server (one time)

These steps assume the MoM web app is already installed in `/home/aiuserdevp/mom`. Sign in to ptgpu2 as `aiuserdevp`.

### 4.1 Check the network

```bash
TENANT=tabung ~/mom/scripts/25-net-check.sh
```

These four must show `OPEN (3/3)`. If not, send `docs/06-network.md` to the network team.

- `login.microsoftonline.com`
- `graph.microsoft.com`
- `tabung.sharepoint.com`
- `tabung-my.sharepoint.com`

### 4.2 Store the credentials

Create the file with private permissions, then open it in an editor. This keeps the secret out of the shell history.

> **If `graph.env` already exists,** skip the `install` line, because it empties the file.

```bash
mkdir -p ~/.config/mom
install -m 600 /dev/null ~/.config/mom/graph.env
nano ~/.config/mom/graph.env
```

Enter these three lines with the values from section 2:

```ini
GRAPH_TENANT_ID=<tenant-id>
GRAPH_CLIENT_ID=<client-id>
GRAPH_CLIENT_SECRET=<secret-value>
```

### 4.3 Install and start the service

> **This restarts the whole MoM app.** A recording being processed at that moment may be marked *Gagal* and need to be processed again. Run it when nothing is in progress.

```bash
cd ~/mom
./scripts/27-install-mom-web.sh
```

The script installs `mom-graph` only if `graph.env` exists.

### 4.4 Check that it is running

```bash
systemctl --user is-active mom-api mom-worker mom-graph mom-llm
tail -n 20 /AI-DATA/logs/mom/mom-graph.log
```

All four services should be `active`. After a fresh start, the log shows `Teams poller ready: every 5 min, last 7 days`.

## 5. Add organisers in MoM

1. Sign in to https://ai2.ptptn.gov.my/mom/ as an administrator and open **Pentadbir**.
2. If the person who will review the minutes has no account, create one under **Pengguna** > **Tambah pengguna**.
3. Under **Import Microsoft Teams**, find **Tambah penganjur**.
4. In **E-mel penganjur Teams**, enter the organiser's Microsoft 365 sign-in address.
5. In **Pemilik mesyuarat dalam sistem ini**, choose the MoM user who will own the imported meetings.
6. Select **Tambah**.

**Choose the owner carefully.** Only the owner and MoM administrators can see the imported meetings. Changing the owner later affects new imports only.

### What the status means

| Status | Meaning |
|---|---|
| **Menunggu semakan pertama** | Not checked yet. Wait about 5 minutes and reload the page. |
| **Aktif** | The last check worked. |
| **Ralat** | The last check failed. The reason is shown below the status; see section 7. |
| **Dihentikan** | Imports are paused for this organiser. |

Use **Hentikan** to pause, **Aktifkan** to resume, and **Buang** to remove an organiser. Meetings already imported are kept.

> **Only the last 7 days are imported.** Older recordings must be uploaded by hand with **+ Mesyuarat baharu**. This also applies after a pause or outage longer than 7 days.

## 6. Test and use

### 6.1 Test with a short meeting

1. The listed organiser schedules a Teams meeting **from their own account**.
2. Start recording and transcription. Speak for two or three minutes, with at least two people.
3. Stop the recording and end the meeting.
4. Wait for Teams to finish processing, then allow up to 5 minutes for the next check.
5. The owner opens MoM. The meeting appears in **Senarai mesyuarat** with a **Teams** badge.
6. When the status is **Siap untuk semakan**, open the meeting.

What matters is who *organised* the meeting, not who pressed Record.

### 6.2 Review the minutes

The minutes are an automatic draft. Always check them before sending them out.

1. **Butiran** tab: check the title, date, time, chair and attendance. MoM fills in the organiser as chair, so correct this if someone else chaired.
2. **Transkrip** tab: correct the speaker names and any misheard words. Select a timestamp to hear that part. Then select **Simpan transkrip**.
3. **Minit** tab: if you changed the transcript, select **Jana semula minit**. Then edit the text and select **Simpan minit**.
4. Select **Muat turun minit (.docx)**.

If a recording is stopped and restarted, each part becomes a separate meeting with the recording time in its title.

## 7. Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| *Polisi akses aplikasi Teams belum diberikan…* or `403 No application access policy` | The policy is missing or not active yet | Check section 3.1. If it was just granted, wait up to 2 hours. |
| `Graph 401` or `invalid_client` | The secret is wrong or has expired | Create a new secret and follow section 8.1. |
| `Graph 403` that does not mention a policy | A permission or admin consent is missing | Check section 2.2. |
| `Graph 404` for an organiser | The email address is wrong | Remove the organiser and add the correct sign-in address. |
| `Graph 502`, `Graph 504` or `Network is unreachable` | A temporary Microsoft or network fault | Usually clears at the next check. If it lasts over an hour, run the network check in 4.1. |
| `recording larger than 3072 MB` | The recording is over the size limit | Extract the audio and upload it with **+ Mesyuarat baharu**. |
| Status is **Aktif** but no meeting appears | Not recorded, still processing in Teams, organised by someone else, or older than 7 days | Check each of these. Also check who owns the import: other users cannot see it. |
| Attendance is empty | Teams had no attendance report ready | Fill it in on the **Butiran** tab. |
| Speakers appear as *Penutur 1*, *Penutur 2* | Transcription was off, or several people shared one device | Enter the names on the **Transkrip** tab. |
| **Semakan terakhir** is more than 15 minutes old | The service has stopped, or it is downloading a large file | Check section 4.4, then restart with the command below. |
| The meeting shows **Gagal** | Transcription or drafting failed | Read the reason on the meeting page, then use **Proses semula rakaman** on the **Butiran** tab. |

Restart the Teams import only. This does not interrupt the web app:

```bash
systemctl --user restart mom-graph
```

## 8. Maintenance

### 8.1 Replace the client secret before it expires

1. Create a new secret (section 2.3). Keep the old one for now.
2. On ptgpu2, edit `~/.config/mom/graph.env` and replace the `GRAPH_CLIENT_SECRET` value.
3. Run `systemctl --user restart mom-graph`.
4. After 5 minutes, check on the **Pentadbir** page that organisers show **Aktif** with a new check time.
5. Delete the old secret in Entra.

### 8.2 Remove an organiser completely

1. In MoM, select **Buang** next to the organiser.
2. In PowerShell, remove their access policy:

```powershell
Grant-CsApplicationAccessPolicy -PolicyName $null `
  -Identity "nama@ptptn.gov.my"
```

### 8.3 Good to know

- **Deleting a meeting is final.** A deleted meeting is not imported again. To restore it, download the recording from Teams and upload it by hand.
- **Recordings are copied to ptgpu2** and stored in `/AI-DATA/mom/data`. Deleting one in Teams does not delete the MoM copy.
- **Tell participants.** Let them know the meeting is recorded and that the recording is used to prepare minutes.
- **Activity is logged** under **Log audit** on the **Pentadbir** page.

## 9. Setup checklist

**Microsoft 365 administrator**

- [ ] Five application permissions added, with admin consent granted
- [ ] Client secret created, with an expiry reminder in the calendar
- [ ] Access policy granted to each organiser
- [ ] Meeting recording and transcription turned on

**Server administrator**

- [ ] Four Microsoft addresses show `OPEN (3/3)`
- [ ] `graph.env` created with mode 600
- [ ] `mom-graph` is `active`

**MoM administrator**

- [ ] Owner account created
- [ ] Organiser added and showing **Aktif**
- [ ] Test meeting imported and its minutes downloaded
