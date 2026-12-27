import { Unzip, UnzipInflate } from 'fflate';

/** One file to send, or why it can't be. */
export type Upload = { name: string; content?: Blob; problem?: 'too_large' | 'damaged' };

// The same limits as `tracks add`: tracks/reading.py and tracks/library.py.
const MAX_TRACK_BYTES = 25 * 1024 ** 2;
const MAX_TRACK_FILES = 10_000;
const TRACK = /^[^.].*\.(gpx|tcx|fit)(\.gz)?$/i;
// Only the last part of a path in a zip or a folder is used: it leads nowhere.
const lastPart = (path: string) => path.split(/[\\/]/).pop() ?? '';

export const isZip = (file: File) => /\.zip$/i.test(file.name);
/** Whether a file of a chosen folder is one to send. */
export const isTrack = (file: File) => TRACK.test(file.name);

/** Every file to send, a zip opened on the way. */
export async function* uploadsIn(files: File[]): AsyncGenerator<Upload> {
  for (const file of files) {
    if (isZip(file)) yield* inZip(file);
    else yield { name: file.name, content: file };
  }
}

/** The track files of a zip, one at a time: neither the zip nor what it unfolds to is held whole. */
async function* inZip(zip: File): AsyncGenerator<Upload> {
  const ready: Upload[] = [];
  let taken = 0;
  let open = 0;
  const unzip = new Unzip((member) => {
    const name = lastPart(member.name);
    if (!TRACK.test(name) || taken >= MAX_TRACK_FILES) return;
    taken += 1;
    open += 1;
    const parts: BlobPart[] = [];
    let size = 0;
    let done = false;
    const finish = (upload: Upload) => {
      if (done) return;
      done = true;
      open -= 1;
      ready.push(upload);
    };
    member.ondata = (error, chunk, final) => {
      if (done) return;
      if (error) return finish({ name, problem: 'damaged' });
      size += chunk.length;
      if (size > MAX_TRACK_BYTES) return finish({ name, problem: 'too_large' });
      parts.push(chunk.slice());
      if (final) finish({ name, content: new Blob(parts) });
    };
    member.start();
  });
  unzip.register(UnzipInflate);
  const reader = zip.stream().getReader();
  let broken = false;
  let seen = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      // "PK": anything else is no zip, whatever it is called.
      if (!seen && (done || value[0] !== 0x50 || value[1] !== 0x4b)) broken = true;
      if (broken) break;
      if (done) {
        unzip.push(new Uint8Array(0), true);
        break;
      }
      seen += value.length;
      unzip.push(value);
      while (ready.length) yield ready.shift()!;
    }
  } catch {
    broken = true;
  } finally {
    await reader.cancel().catch(() => undefined);
  }
  while (ready.length) yield ready.shift()!;
  if (broken || open > 0) yield { name: zip.name, problem: 'damaged' };
}
