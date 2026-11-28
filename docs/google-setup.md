# Google setup for household mail

One-time setup of the Google side of the household mail intake. Nothing here is specific to a household: replace the placeholders with your own values and keep the real ones out of this repository.

The agent reads a **bot mailbox** that your own Gmail forwards to, and writes only to a **Family calendar** owned by the bot account. It never signs in to a personal mailbox.

## 1. Bot account and Family calendar

1. Create a new Google account for the bot with a strong password, 2-step verification, and recovery pointing to your own account. Check that signing in with 2-step verification works.
2. In the bot account's Google Calendar, create a calendar named "Family".
3. Share it with each family member's Google account with the permission **Make changes to events**.
4. Copy the calendar ID (calendar settings > **Integrate calendar**). It goes into the add-on option `family_calendar_id`.
5. Check: an entry created in the calendar shows up in each member's calendar app.

## 2. Google Cloud project and OAuth client

Sign in to the Google Cloud console as the **bot account**.

1. Open the Personal mode page, https://console.cloud.google.com/auth/overview/personal, and create a Personal-mode project. Personal mode limits authorization to the account that created the app. It needs no verification, shows no unverified-app warning, and tokens do not expire after 7 days. A project cannot be switched into Personal mode later, so create a new one rather than reuse a configured project.
2. Choose application type **Desktop app**. Leave **Use this client for an AI-powered agent** unticked. Accept the terms and continue.
3. Download the client JSON and keep it outside any repository, for example `~/.config/hermes-household/client_secret.json`. The secret cannot be shown again.
4. In **APIs & Services > Library**, enable **Gmail API** and **Google Calendar API** for this project. The `*mcp.googleapis.com` services are not used.

If Google ever refuses the Gmail scope in Personal mode, use an **External** app instead: Auth Platform > Audience > External > **Publish app** (In production), add the two scopes under Data Access, and click through the one-time "unverified app" warning when authorizing.

## 3. Authorize once and give the token to the add-on

On a laptop, from `hermes_household/agent/mcp/household/` in this repository:

```sh
python3 -m household_mcp.bootstrap --client-secret ~/.config/hermes-household/client_secret.json --out ~/.config/hermes-household/google-token.json --no-browser
```

Open the printed URL signed in as the **bot account** and approve. The consent screen must request only **Gmail** (`gmail.modify`) and **Calendar events** (`calendar.events`); the command refuses any other scope. Then upload the token to the add-on config folder as `household/google-token.json` (File editor or Samba) and restart the add-on. The server refreshes the token itself.

The token can read and modify the bot mailbox, and `gmail.modify` can technically send mail. The household servers contain no send code and only allow a fixed list of Google API requests, but treat the file as a secret: it is readable only by the agent user inside the add-on.

## 4. Forward your mail to the bot

In **your own** Gmail:

1. **Settings > Forwarding and POP/IMAP > Add a forwarding address**: enter the bot address and confirm it with the code that arrives in the bot mailbox. Do **not** turn on "Forward a copy of incoming mail": it forwards everything, including login codes.
2. Create a filter that matches everything except what must never leave your inbox, and forwards it. In the **Has the words** field, use exclusions only:

   ```
   -from:(bank.example OR payments.example) -subject:("verification code" OR "security code" OR "one-time" OR "password reset" OR "reset your password" OR verificatiecode OR wachtwoord OR inlogcode)
   ```

   Replace the domains with your banks, brokers and any other sender of codes or personal data. Check the exclusions: search your inbox with the same query and confirm that mail from those senders is not in the results.
3. On the next step choose **Forward it to** the bot address and nothing else.
4. Send yourself a test email. It should appear in the bot mailbox with the original `From` and `Message-ID`, and an `X-Forwarded-For` header naming your address first.

Forwarding applies only to mail that arrives after the filter exists.

## Undo

1. In your Gmail, delete the forwarding filter and remove the forwarding address.
2. In the bot account, open Google Account > Security > **Third-party access** and remove the app, or delete the OAuth client in the Cloud console. The token stops working at once.
3. Delete the Family calendar to remove its entries in bulk, and delete `household/google-token.json` from the add-on config folder.
