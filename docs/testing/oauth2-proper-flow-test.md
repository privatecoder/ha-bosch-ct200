# Experiment: Home Assistant OAuth2 redirect (historical)

> **Historical and closed.** This records why the integration uses the manual sign-in
> described in the [README](../../README.md#sign-in). The test config flow used for the
> experiment no longer exists.

## Question

Could the integration use Home Assistant's `AbstractOAuth2FlowHandler`, so that the
sign-in redirects back to Home Assistant automatically instead of requiring the user to
copy the authorization code from the browser?

- The available client ID `762162C0-FA2D-4540-AE66-6489F189FADC` is the public client ID
  of the Bosch EasyControl app; its redirect URI is
  `com.bosch.tt.dashtt.pointt://app/login`.
- Home Assistant's redirect URI is `https://my.home-assistant.io/redirect/oauth`.

## Tested redirect

A temporary config flow (integration version at the time: 0.28.2, February 2026) built
the authorization URL with Home Assistant's redirect URI:

```text
https://singlekey-id.com/auth/connect/authorize?
  client_id=762162C0-FA2D-4540-AE66-6489F189FADC
  &redirect_uri=https://my.home-assistant.io/redirect/oauth
  &response_type=code
  &code_challenge=...
  &code_challenge_method=S256
```

## Observed result

SingleKey ID rejected the request with the error page *Fehlkonfigurierte Anwendung*
(misconfigured application). The client ID is registered only for the app's redirect
URI.

## Decision

Keep the manual PKCE flow: the user signs in in the browser and pastes the redirect URL
(with the authorization code) into the Home Assistant dialog. An automatic redirect
would need a client registration with Home Assistant's redirect URI from Bosch.
