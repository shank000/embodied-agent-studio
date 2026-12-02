import { defineConfig } from 'vite';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = dirname(fileURLToPath(import.meta.url));

// The bootstrap and application must come from the same build. Content-named
// assets prevent an older public/studio-boot.{js,css} from breaking the mask.
function versionedBootstrap() {
  let config;
  return {
    name: 'versioned-studio-bootstrap',
    apply: 'build',
    enforce: 'post',
    configResolved(value) { config = value; },
    generateBundle(_options, bundle) {
      const html = bundle['index.html'];
      const tag = '<script src="/studio-boot.js"></script>';
      if (html?.type !== 'asset' || typeof html.source !== 'string' || !html.source.includes(tag)) {
        this.error('The early studio bootstrap is missing from index.html.');
      }
      const source = readFileSync(resolve(config.publicDir, 'studio-boot.js'), 'utf8');
      const ref = this.emitFile({type: 'asset', name: 'studio-boot.js', source});
      html.source = html.source.replace(tag, `<script src="${config.base}${this.getFileName(ref)}"></script>`);
      const cssTag = '<link rel="stylesheet" href="/studio-boot.css">';
      if (html.source.includes(cssTag)) {
        const localCss = resolve(config.publicDir, 'studio-boot.css');
        const fallbackCss = resolve(repoRoot, 'public/studio-boot.css');
        const cssPath = existsSync(localCss) ? localCss : fallbackCss;
        const cssSource = readFileSync(cssPath, 'utf8');
        const cssRef = this.emitFile({type: 'asset', name: 'studio-boot.css', source: cssSource});
        html.source = html.source.replace(cssTag, `<link rel="stylesheet" href="${config.base}${this.getFileName(cssRef)}">`);
      }
    },
  };
}


// Emit the documentation as a module chunk and expose its actual hashed URL.
// A URL import (rather than retrying the same import expression) lets failed
// browser module fetches recover without reloading the active workspace.
function manualContentUrl(){
  const id='virtual:manual-content-url',resolved='\\0'+id;
  let config;
  return {
    name:'manual-content-url',
    configResolved(value){config=value;},
    resolveId(source){if(source===id)return resolved;},
    load(source){
      if(source!==resolved)return;
      if(config.command==='serve')return 'export default '+JSON.stringify(config.base+'src/manual_content.js')+';';
      const ref=this.emitFile({type:'chunk',id:resolve(config.root,'src/manual_content.js'),name:'manual_content',preserveSignature:'strict'});
      return 'export default import.meta.ROLLUP_FILE_URL_'+ref+';';
    },
  };
}

export default defineConfig({
  plugins: [versionedBootstrap(),manualContentUrl()],
  server: {
    host: '127.0.0.1', port: 5173, strictPort: true,
    proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false } },
    watch: { ignored: ['**/.venv/**', '**/vendor/**', '**/server/**', '**/*.log'] },
  },
});
