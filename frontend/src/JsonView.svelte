<script>
  import { escapeHtml } from './lib/markdown.js';
  let { value } = $props();
  function highlight(obj) {
    const json = JSON.stringify(obj, null, 2) ?? '';
    const pattern = /"(?:\\.|[^"\\])*"(?::)?|\b(?:true|false|null)\b|-?\d+(?:\.\d+)?(?:e[+-]?\d+)?/gi;
    return json.replace(pattern, (token) => {
      const color = token.endsWith(':') ? '#813e9c' : token.startsWith('"') ? '#03785d' : '#b74924';
      return '<span style="color:' + color + '">' + escapeHtml(token) + '</span>';
    });
  }
</script>

<pre>{@html highlight(value)}</pre>

<style>
  pre {
    padding: 16px;
    border-radius: 14px;
    background: var(--bg);
    font: 14px/1.6 var(--mono);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
</style>
