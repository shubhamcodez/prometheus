---
name: google-workspace
description: Use Google Calendar and Gmail. Use for meetings, inbox, reading mail, and sending mail.
tools: google
domain_concepts: calendar, gmail, email, inbox, meeting, schedule
inputs: UserPrompt
produces: CalendarEvents, EmailList, GoogleMutationReceipt
actions_used: google.calendar.read, google.gmail.read, google.calendar.write, google.gmail.send
requires_state: GoogleOAuth
verifiers: api_status_ok
---

Use the signed-in Google session. Do not drive the Gmail or Calendar website with the mouse.
