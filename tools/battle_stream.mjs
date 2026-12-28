// One isolated Node process per worker. The host supplies a bounded frame and
// waits for its reply before sending another. No sockets or per-job files.
import { readSync, writeSync } from 'node:fs';

function read(size, eof = false) {
  const bytes = Buffer.allocUnsafe(size);
  for (let offset = 0; offset < size;) {
    const n = readSync(0, bytes, offset, size - offset);
    if (!n) {
      if (eof && offset === 0) return null;
      throw Error('incomplete input frame');
    }
    offset += n;
  }
  return bytes;
}

function write(bytes) {
  for (let offset = 0; offset < bytes.length;) {
    offset += writeSync(1, bytes, offset, bytes.length - offset);
  }
}

export function serve(dispatch) {
  for (;;) {
    const header = read(4, true);
    if (!header) return;
    const size = header.readUInt32BE();
    if (!size || size > 161000000) throw Error('oversize input frame');
    const request = JSON.parse(read(size).toString('utf8'));
    const result = dispatch(request);
    const bytes = Buffer.from(JSON.stringify(result));
    const {user, system} = process.cpuUsage();
    // Retire before the cumulative OS CPU limit. A fresh process takes the next job.
    const retire = user + system >= 45000000;
    const reply = Buffer.alloc(5);
    reply.writeUInt32BE(bytes.length);
    reply[4] = Number(retire);
    write(reply);
    write(bytes);
    if (retire) return;
  }
}
