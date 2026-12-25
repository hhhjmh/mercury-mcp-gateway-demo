// Run only from the disposable admin-web directory, and stop via the owning test.
import {preview} from '../../admin-web/node_modules/vite/dist/node/index.js'
import {existsSync} from 'node:fs'

const server = await preview({preview:{host:'127.0.0.1', port:5173, strictPort:true}})
const timer = setInterval(async () => {
  if (!existsSync(process.argv[2])) return
  clearInterval(timer)
  await server.close()
}, 200)
