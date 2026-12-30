# 04 — Microsoft 365 setup (for the tenant admin)

These steps let the MoM app on ptgpu2 read Teams meeting recordings through Microsoft Graph. They need a **Global Admin / Teams Admin**.

> Verify permission names and endpoints against current Microsoft Graph docs when executing. Graph evolves, and some meeting APIs have been beta‑only at times.

## 1. App registration (Entra ID)
1. Entra admin center → **App registrations** → New registration
   - Name: `PTPTN-MoM`
   - Supported accounts: *this organization only*
2. **Certificates & secrets**: create a client secret (or, preferably, upload a certificate). Record the **client ID** and **secret**. PTPTN's tenant is already known: ID `9f4d3266-0a7f-4b13-84e0-a9701025db2e`, SharePoint name `tabung` (`tabung.sharepoint.com`).
3. **API permissions** → Microsoft Graph → **Application permissions**:

   | Permission | Used for |
   |---|---|
   | `OnlineMeetings.Read.All` | meeting subject, time, organizer |
   | `OnlineMeetingRecording.Read.All` | list + download recordings |
   | `OnlineMeetingTranscript.Read.All` | Teams' own transcript (optional cross‑check) |
   | `OnlineMeetingArtifact.Read.All` | attendance report → attendee names |
   | `User.Read.All` | resolve user IDs/names |
4. **Grant admin consent**.

## 2. Teams Application Access Policy
Application permissions for online meetings only work for users covered by this policy:
```powershell
Install-Module MicrosoftTeams
Connect-MicrosoftTeams

New-CsApplicationAccessPolicy -Identity "PTPTN-MoM-Policy" `
  -AppIds "<client-id>" -Description "MoM app reads meeting recordings"

# Start with a pilot group of meeting organizers…
Grant-CsApplicationAccessPolicy -PolicyName "PTPTN-MoM-Policy" -Identity "user@ptptn.gov.my"
# …or the whole tenant later:
# Grant-CsApplicationAccessPolicy -PolicyName "PTPTN-MoM-Policy" -Global
```
Microsoft says up to ~30 minutes; at PTPTN on 2026‑10‑29 it took **about 80 minutes**. Until then, listing recordings works but every per‑meeting call returns `403 No application access policy found for this app`. Check with:
```powershell
Get-CsApplicationAccessPolicy | Format-List Identity, AppIds      # AppIds = the Application (client) ID
Get-CsOnlineUser -Identity user@ptptn.gov.my | Format-List ApplicationAccessPolicy
```
After granting a new organiser, add them on the MoM **Pentadbir** page (or `scripts/28-teams-source.py add`). The page shows the 403 until the policy is live.

## 3. Teams meeting policy
- **Cloud recording**: on (for the pilot users)
- **Transcription**: recommended. We transcribe ourselves, but Teams' transcript tells us who spoke, and the import uses it to name the speakers.

## 4. What the app calls (polling, no webhook)
```
POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token       (client credentials)
GET  /users/{organizerId}/onlineMeetings/getAllRecordings(meetingOrganizerUserId='{organizerId}',startDateTime=…)
GET  /users/{organizerId}/onlineMeetings/{meetingId}                       (subject, times)
GET  /users/{organizerId}/onlineMeetings/{meetingId}/recordings/{id}/content   (MP4)
GET  /users/{organizerId}/onlineMeetings/{meetingId}/attendanceReports    (attendees)
GET  /users/{organizerId}/onlineMeetings/{meetingId}/transcripts          (Teams transcript, for speaker names)
```
All outbound hosts are open ([06-network.md](06-network.md)). A few `login.microsoftonline.com` addresses sometimes don't answer, so `mom/graph.py` gives up a connection after 10 s and retries.

The credentials live in `~/.config/mom/graph.env` on ptgpu2 (mode 600: `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET`), which the `mom-graph` unit reads.

## 5. Live bot (Phase 4 only)
- Azure Bot resource → Teams channel → **enable calling**, with the webhook URL on the DMZ Windows VM
- Extra application permissions: `Calls.JoinGroupCall.All`, `Calls.AccessMedia.All` (+ admin consent)
- The bot must set recording status (`updateRecordingStatus`) before it processes media, so participants see the recording/transcription notice

## Hand‑over to the MoM team
Send securely: tenant ID, client ID, secret/certificate, and the list of pilot organizer accounts.
