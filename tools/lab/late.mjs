// Stands between a server and PostgreSQL. Each answer comes MS milliseconds later, as if the database were far away.
// Writes down every packet of the server, that is everything that it sends before it waits:
//
//     {"at": 1798811165505, "link": 3, "said": ["BEGIN", "SELECT 1"]}
//
//     node late.mjs PORT MS
import { connect, createServer } from 'node:net'

const [port, late] = process.argv.slice(2).map(Number)
const later = work => late ? setTimeout(work, late) : work()
let links = 0

/** The statements between a server and its next wait. The first messages of a connection have no letter. */
function listener(link) {
  let rest = Buffer.alloc(0), begun = false, said = []
  const names = new Map()
  const until = (bytes, from) => bytes.toString('utf8', from, bytes.indexOf(0, from))
  return chunk => {
    rest = Buffer.concat([rest, chunk])
    for (;;) {
      const head = begun ? 1 : 0
      if (rest.length < head + 4) return
      const size = head + rest.readInt32BE(head)
      if (rest.length < size) return
      const letter = begun ? String.fromCharCode(rest[0]) : '', body = rest.subarray(head + 4, size)
      rest = rest.subarray(size)
      // Before the real beginning a server can ask for encryption.
      if (!begun) begun = body.readInt32BE(0) === 196608
      else if (letter === 'P') {
        const name = until(body, 0)
        names.set(name, until(body, Buffer.byteLength(name) + 1))
      } else if (letter === 'B') said.push(names.get(until(body, body.indexOf(0) + 1)) ?? '?')
      else if (letter === 'Q') said.push(until(body, 0))
      if (letter === 'S' || letter === 'Q') {
        console.log(JSON.stringify({ at: performance.timeOrigin + performance.now(), link, said }))
        said = []
      }
    }
  }
}

createServer({ noDelay: true }, server => {
  const database = connect({ port: 5432, host: '127.0.0.1', noDelay: true })
  server.on('data', listener(links++)).on('data', chunk => database.write(chunk))
  database.on('data', chunk => later(() => server.write(chunk))).on('close', () => later(() => server.end()))
  server.on('close', () => database.end())
  for (const [one, other] of [[server, database], [database, server]]) one.on('error', () => other.destroy())
}).listen(port, '127.0.0.1', () => console.log('ready'))
