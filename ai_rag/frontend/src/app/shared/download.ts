/**
 * Save a Blob fetched through HttpClient (so the bearer token is attached) as a browser
 * download. Used by the export split-button, the document download action and the Q&A
 * template link.
 */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = 'noopener';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  // Revoke on the next macrotask: Safari cancels the download if the URL dies too early.
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
