"use strict";
{
  // Hand the one-time response to the console tab, then drop it from the address bar.
  // It is useless without the PKCE verifier, which never leaves that tab's memory.
  const channel = new BroadcastChannel("21id-docs-oauth");
  channel.postMessage(location.search);
  channel.close();
  history.replaceState(null, "", location.pathname);
  window.close();
}
