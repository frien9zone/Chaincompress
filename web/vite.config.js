import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const contracts = ['ModelAudit', 'FileRegistry', 'StorageDeal']
const abiModule = 'virtual:chaincompress-abi'

export default defineConfig({
  plugins: [react(), {
    name: 'chaincompress-abi',
    resolveId(id) { return id === abiModule ? `\0${id}` : undefined },
    load(id) {
      if (id !== `\0${abiModule}`) return
      const byName = {}
      for (const name of contracts) {
        try {
          const artifact = new URL(`../out/${name}.sol/${name}.json`, import.meta.url)
          byName[name] = JSON.parse(readFileSync(artifact, 'utf8')).abi
        } catch (error) {
          throw new Error(`Missing or invalid Foundry artifact ${name}. Run forge build from the repository root.`, { cause: error })
        }
      }
      return `export default ${JSON.stringify(byName)}`
    },
  }],
  build: {
    rolldownOptions: { output: { codeSplitting: { groups: [
      { name: 'ethereum', test: /[\\/]node_modules[\\/]ethers[\\/]/ },
    ] } } },
  },
  server: { host: '127.0.0.1', port: 5173, strictPort: true, fs: { allow: [fileURLToPath(new URL('.', import.meta.url))] } },
})
