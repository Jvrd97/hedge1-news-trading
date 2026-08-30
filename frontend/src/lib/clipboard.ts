/**
 * Copy text to the clipboard, falling back to the legacy execCommand path.
 *
 * `navigator.clipboard` only exists in a secure context, so a plain-HTTP
 * deployment (LAN, port-forward) would otherwise silently fail to copy.
 */
export async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    return;
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
  }
}
