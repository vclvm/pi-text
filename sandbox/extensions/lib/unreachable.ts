/**
 * A request the sandbox's proxy couldn't take to Jira or Confluence (a name that doesn't resolve in
 * the VM, no route, a timeout): the proxy answers 502/504 with its own page. Said in words the model
 * can pass on, and with what the user does: the model can't fix the sandbox's network, so it must
 * not go looking for other ways (a "skill", curl, the web tools).
 */
export function unreachable(status: number, body: string, service: string, host: string): string | null {
  if (![502, 503, 504].includes(status)) return null;
  const text = body.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
  const reason = /name resolution|Name or service not known|nodename nor servname|getaddrinfo/i.test(text)
    ? `its name ${host} doesn't resolve inside the sandbox`
    : /timed? ?out/i.test(text) ? `${host} didn't answer in time`
    : `the sandbox's proxy couldn't connect to ${host}`;
  return `${service} is unreachable from the sandbox: ${reason} (${text.slice(0, 200) || `HTTP ${status}`}). ` +
    "This is the sandbox's network, not the page: other ways from here (curl, web tools, looking for a skill) " +
    `won't work either, so don't try them. Tell the user: run \`pibox setup\` on the Mac while ${host} resolves ` +
    "there (VPN connected), then `pibox up`, and start Pi again.";
}
