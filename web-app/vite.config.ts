import fs from 'node:fs';
import path from 'node:path';
import { defineConfig } from 'vite';
import preact from '@preact/preset-vite';

export default defineConfig({
  base: './',
  plugins: [
    {
      name: 'clean-console-assets',
      configResolved(cfg) {
        if (cfg.command === 'build') {
          const assetsDir = path.resolve(cfg.root, cfg.build.outDir, 'assets');
          if (fs.existsSync(assetsDir)) {
            for (const entry of fs.readdirSync(assetsDir)) {
              try {
                fs.unlinkSync(path.join(assetsDir, entry));
              } catch {
                // ignore locked entries
              }
            }
          }
        }
      },
    },
    preact(),
  ],
  resolve: {
    alias: {
      '@remote-ai/contracts': path.resolve(__dirname, '../packages/contracts/src'),
      '@remote-ai/client-runtime': path.resolve(__dirname, '../packages/client-runtime/src'),
    },
  },
  server: {
    fs: {
      allow: ['..'],
    },
  },
  build: {
    outDir: '../web/console',
    emptyOutDir: true,
    sourcemap: false,
    target: 'es2020',
    rollupOptions: {
      output: {
        entryFileNames: 'assets/[name]-[hash].js',
        chunkFileNames: 'assets/[name]-[hash].js',
        assetFileNames: 'assets/[name]-[hash].[ext]'
      }
    }
  },
  worker: {
    format: 'es',
    rollupOptions: {
      output: {
        entryFileNames: 'assets/[name]-[hash].js'
      }
    }
  }
});
