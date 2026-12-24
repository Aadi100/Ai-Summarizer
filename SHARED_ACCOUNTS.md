# One Radixyn account across tools

The summarizer's `app/accounts.py` has no summarizer-specific code, so the slide maker and the WhatsApp
assistant can use the same file (copy it, or import it) and share logins, API keys and plans.

- **Same database:** every tool sets `MONGODB_URI` and `RADIXYN_ACCOUNTS_DB=radixyn_accounts` (a MongoDB database).
  Tables: `users` (email, scrypt password hash, plan, plan_until, plan_source), `api_keys` (sha256 of key),
  `usage` (user, tool, month, metric, amount), `billing_events` (Paddle/Gumroad, de-duplicated).
- **Same secret:** every tool sets the same `RADIXYN_SECRET`. A sign-in token is
  `base64url(json{u,v,e}).base64url(HMAC-SHA256)`, valid 30 days; changing the password ends all tokens.
- **One cookie:** with `RADIXYN_COOKIE_DOMAIN=.radixyn.com`, the `rdx_token` cookie set by
  notes.radixyn.com also signs the user in on slides.radixyn.com.
- **Plans:** `free`, `pro`, `max` everywhere; each tool sets its own limits per plan and meters usage
  under its own `tool` name (`summarizer`, `slides`, `whatsapp`), so the same Pro payment unlocks all tools.
- **Payments:** only one tool needs to receive the Paddle/Gumroad webhooks, since they write to the shared
  `users` table.
