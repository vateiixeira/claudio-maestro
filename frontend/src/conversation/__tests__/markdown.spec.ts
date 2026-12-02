import { describe, expect, it } from 'vitest'
import { dirname, joinPath, markdownFileRef, markdownViewHref, parseMarkdownRef, renderMarkdown, slugify } from '../markdown'

describe('renderMarkdown', () => {
  it('não renderiza HTML cru', () => {
    const html = renderMarkdown('oi <script>alert(1)</script> <img src=x onerror="alert(2)">')
    expect(html).not.toContain('<script')
    expect(html).not.toContain('<img')
    expect(html).toContain('&lt;script&gt;')
  })

  it('bloqueia links javascript:', () => {
    expect(renderMarkdown('[x](javascript:alert(1))')).not.toContain('href="javascript')
  })

  it('realça blocos de código', () => {
    const html = renderMarkdown('```python\ndef f(): pass\n```')
    expect(html).toContain('hljs-keyword')
  })

  it('escapa código de linguagem desconhecida', () => {
    expect(renderMarkdown('```zzz\n<b>x</b>\n```')).toContain('&lt;b&gt;')
  })

  it('envolve bloco cercado com botão de copiar', () => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown('```py\nx = 1\n```')
    expect(el.querySelectorAll('.code-block')).toHaveLength(1)
    const block = el.querySelector('.code-block')!
    expect(block.querySelectorAll('button[data-code-copy]')).toHaveLength(1)
    expect(block.querySelector('button')!.getAttribute('aria-label')).toBe('Copiar código')
    expect(block.querySelector('button')!.textContent).toBe('Copiar')
    expect(block.querySelector('pre')).not.toBeNull()
  })

  it('bloco sem linguagem também ganha o botão', () => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown('```\nsó texto\n```')
    expect(el.querySelectorAll('.code-block button[data-code-copy]')).toHaveLength(1)
  })

  it('com runnable, bloco de shell ganha o play antes do Copiar e data-lang', () => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown('```bash\nls -la\n```', { runnable: true })
    const block = el.querySelector('.code-block')!
    expect(block.getAttribute('data-lang')).toBe('bash')
    const run = block.querySelector('button[data-code-run]')!
    expect(run.getAttribute('aria-label')).toBe('Rodar no terminal')
    expect(run.classList.contains('code-run')).toBe(true)
    expect(run.querySelector('svg')).not.toBeNull()
    expect(run.querySelector('span')!.textContent).toBe('Rodar')
    const buttons = [...block.querySelectorAll('button')]
    expect(buttons.map((b) => b.hasAttribute('data-code-run') ? 'run' : 'copy')).toEqual(['run', 'copy'])
  })

  it('sem runnable não há play', () => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown('```bash\nls -la\n```')
    expect(el.querySelector('[data-code-run]')).toBeNull()
    expect(el.querySelector('.code-block')!.hasAttribute('data-lang')).toBe(false)
  })

  it('com runnable, bloco json não ganha play', () => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown('```json\n{"a": 1}\n```', { runnable: true })
    expect(el.querySelector('[data-code-run]')).toBeNull()
    expect(el.querySelector('[data-code-copy]')).not.toBeNull()
  })

  it('com runnable, bloco sem linguagem só ganha play se parecer comando', () => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown('```\ngit status\n```\n\n```\nsó texto\n```', { runnable: true })
    const blocks = el.querySelectorAll('.code-block')
    expect(blocks[0]!.querySelector('[data-code-run]')).not.toBeNull()
    expect(blocks[0]!.getAttribute('data-lang')).toBe('')
    expect(blocks[1]!.querySelector('[data-code-run]')).toBeNull()
  })

  it('código inline não ganha botão', () => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown('use `x` aqui')
    expect(el.querySelector('.code-block')).toBeNull()
    expect(el.querySelector('button')).toBeNull()
  })
})

function dom(html: string): HTMLElement {
  const el = document.createElement('div')
  el.innerHTML = html
  return el
}

describe('parseMarkdownRef', () => {
  it('aceita caminhos relativos, absolutos e com til', () => {
    expect(parseMarkdownRef('docs/plano.md')).toEqual({ path: 'docs/plano.md', anchor: null })
    expect(parseMarkdownRef('/home/vi/x/README.MD')).toEqual({ path: '/home/vi/x/README.MD', anchor: null })
    expect(parseMarkdownRef('~/notas.md')).toEqual({ path: '~/notas.md', anchor: null })
    expect(parseMarkdownRef('  plano.md  ')).toEqual({ path: 'plano.md', anchor: null })
  })

  it('separa a âncora e descarta a linha', () => {
    expect(parseMarkdownRef('docs/a.md#tarefa-2')).toEqual({ path: 'docs/a.md', anchor: 'tarefa-2' })
    expect(parseMarkdownRef('plano.md:12')).toEqual({ path: 'plano.md', anchor: null })
    expect(parseMarkdownRef('plano.md:12-20')).toEqual({ path: 'plano.md', anchor: null })
  })

  it('recusa o que não é caminho de .md', () => {
    for (const text of ['', 'plano.mdx', 'a.py', 'uv run a.md', 'https://x.com/a.md', 'file:///a.md', 'mailto:a.md', 'javascript:a.md', 'md']) {
      expect(parseMarkdownRef(text)).toBeNull()
    }
  })
})

describe('caminhos', () => {
  it('junta e normaliza', () => {
    expect(joinPath('/p/docs/plans', '../specs/a.md')).toBe('/p/docs/specs/a.md')
    expect(joinPath('/p/docs', './a.md')).toBe('/p/docs/a.md')
    expect(joinPath('/p/docs', '/abs/a.md')).toBe('/abs/a.md')
    expect(joinPath('/p/docs', '~/a.md')).toBe('~/a.md')
    expect(dirname('/p/docs/a.md')).toBe('/p/docs')
  })

  it('monta o endereço da página de leitura', () => {
    expect(markdownViewHref('s 1', { path: 'docs/plano ação.md', anchor: 'seção' }))
      .toBe('/sessions/s%201/ver?caminho=docs%2Fplano%20a%C3%A7%C3%A3o.md#se%C3%A7%C3%A3o')
    expect(markdownViewHref('s1', { path: 'a.md', anchor: null })).toBe('/sessions/s1/ver?caminho=a.md')
  })

  it('slugify tira acentos e pontuação', () => {
    expect(slugify('Tarefa 2: Ação & reação')).toBe('tarefa-2-acao-reacao')
  })
})

describe('links de leitura', () => {
  it('código inline .md vira link em aba nova com a sessão', () => {
    const a = dom(renderMarkdown('veja `docs/plano.md` agora', { sessionId: 's1' })).querySelector('a')!
    expect(a.getAttribute('href')).toBe('/sessions/s1/ver?caminho=docs%2Fplano.md')
    expect(a.hasAttribute('data-md-view')).toBe(true)
    expect(a.getAttribute('target')).toBe('_blank')
    expect(a.getAttribute('rel')).toBe('noopener noreferrer')
    expect(a.querySelector('code')!.textContent).toBe('docs/plano.md')
  })

  it('sem sessão nada vira link de leitura', () => {
    expect(dom(renderMarkdown('`docs/plano.md`')).querySelector('a')).toBeNull()
  })

  it('código inline que não é .md continua só código', () => {
    expect(dom(renderMarkdown('`uv run pytest`', { sessionId: 's1' })).querySelector('a')).toBeNull()
  })

  it('link markdown .md vira link de leitura, decodificando o href', () => {
    const a = dom(renderMarkdown('[o plano](docs/plano%20novo.md#fim)', { sessionId: 's1' })).querySelector('a')!
    expect(a.getAttribute('href')).toBe('/sessions/s1/ver?caminho=docs%2Fplano%20novo.md#fim')
    expect(a.hasAttribute('data-md-view')).toBe(true)
  })

  it('links externos continuam abrindo fora', () => {
    const a = dom(renderMarkdown('[x](https://x.com/a.md)', { sessionId: 's1' })).querySelector('a')!
    expect(a.getAttribute('href')).toBe('https://x.com/a.md')
    expect(a.hasAttribute('data-md-view')).toBe(false)
    expect(a.getAttribute('target')).toBe('_blank')
  })

  it('código dentro de link não gera link dentro de link', () => {
    const el = dom(renderMarkdown('[`a.md`](b.md)', { sessionId: 's1' }))
    expect(el.querySelectorAll('a')).toHaveLength(1)
    expect(el.querySelector('a')!.getAttribute('href')).toBe('/sessions/s1/ver?caminho=b.md')
  })

  it('na leitura, relativos partem da pasta do documento e abrem na mesma aba', () => {
    const el = dom(renderMarkdown('[spec](../specs/a.md) e `outro.md` e [topo](#inicio)', {
      sessionId: 's1', baseDir: '/p/docs/plans', reader: true,
    }))
    const [spec, code, top] = Array.from(el.querySelectorAll('a'))
    expect(spec!.getAttribute('href')).toBe('/sessions/s1/ver?caminho=%2Fp%2Fdocs%2Fspecs%2Fa.md')
    expect(spec!.hasAttribute('target')).toBe(false)
    expect(code!.getAttribute('href')).toBe('/sessions/s1/ver?caminho=%2Fp%2Fdocs%2Fplans%2Foutro.md')
    expect(code!.hasAttribute('target')).toBe(false)
    expect(top!.hasAttribute('target')).toBe(false)
  })

  it('na leitura os títulos ganham id', () => {
    const el = dom(renderMarkdown('# Plano\n\n## Tarefa 1: Ação\n\n## Tarefa 1: Ação', { reader: true }))
    expect(Array.from(el.querySelectorAll('h1, h2')).map((h) => h.id)).toEqual(['md-plano', 'md-tarefa-1-acao', 'md-tarefa-1-acao-2'])
  })

  it('fora da leitura os títulos não ganham id', () => {
    expect(dom(renderMarkdown('# Plano')).querySelector('h1')!.id).toBe('')
  })
})

describe('caixas de tarefa', () => {
  it('viram caixas desabilitadas, marcadas ou não', () => {
    const el = dom(renderMarkdown('- [ ] um\n- [x] dois\n- [X] três\n- normal'))
    const boxes = Array.from(el.querySelectorAll<HTMLInputElement>('input.task-checkbox'))
    expect(boxes.map((b) => b.checked)).toEqual([false, true, true])
    expect(boxes.every((b) => b.disabled)).toBe(true)
    expect(el.querySelectorAll('li.task-item')).toHaveLength(3)
    expect(el.querySelectorAll('li')[0]!.textContent!.trim()).toBe('um')
  })

  it('colchetes fora de lista continuam texto', () => {
    expect(dom(renderMarkdown('[ ] solto')).querySelector('input')).toBeNull()
  })
})

describe('markdownFileRef', () => {
  it('aceita caminho de ferramenta com espaço, acento e extensão em maiúsculas', () => {
    expect(markdownFileRef('/p/plano ação.md')).toEqual({ path: '/p/plano ação.md', anchor: null })
    expect(markdownFileRef('/p/README.MD')).toEqual({ path: '/p/README.MD', anchor: null })
    expect(markdownFileRef('  docs/a.md  ')).toEqual({ path: 'docs/a.md', anchor: null })
  })

  it('recusa outras extensões, vazio e URLs', () => {
    expect(markdownFileRef('/p/a.py')).toBeNull()
    expect(markdownFileRef('/p/a.md.bak')).toBeNull()
    expect(markdownFileRef('')).toBeNull()
    expect(markdownFileRef('https://x.com/a.md')).toBeNull()
    expect(markdownFileRef('file:///p/a.md')).toBeNull()
  })
})

describe('links de artefatos', () => {
  const sid = '9ae3de62-18c2-4259-959d-8bb801f3f341'
  const scratch = `/tmp/claude-1000/-home-vi-dev-ecommerce-dash/${sid}/scratchpad/migracao.sql`

  it('abre caminhos absolutos no texto, no código inline e nos links Markdown', () => {
    const html = renderMarkdown(`Arquivo: ${scratch}.\n\n\`${scratch}\`\n\n[SQL](${scratch})`, { sessionId: sid })
    const links = Array.from(dom(html).querySelectorAll('a'))
    expect(links).toHaveLength(3)
    for (const link of links) {
      const url = new URL(link.href, 'http://localhost')
      expect(url.pathname).toBe(`/sessions/${sid}/arquivo`)
      expect(url.searchParams.get('rascunho')).toBe(scratch)
      expect(link.target).toBe('_blank')
    }
    expect(links[0]!.textContent).toBe(scratch)
  })

  it('reconhece links do Codex com espaços e referência de linha', () => {
    const html = renderMarkdown('[arquivo](/projetos/loja/reserva%20nova.py#L12) e `src/main.ts:7:4`', { sessionId: sid })
    const [link, code] = Array.from(dom(html).querySelectorAll('a'))
    expect(link?.getAttribute('href')).toBe(`/sessions/${sid}/arquivo?caminho=%2Fprojetos%2Floja%2Freserva%20nova.py&linha=12`)
    expect(code?.getAttribute('href')).toBe(`/sessions/${sid}/arquivo?caminho=src%2Fmain.ts&linha=7`)
  })

  it.each(['PNG', 'py', '123', 'extensão-com-hífen', 'extensaocommaisde16caracteres'])(
    'reconhece caminhos com a extensão %s nas três formas de citação', (extension) => {
      const path = `/projetos/loja/arquivo.${extension}`
      const html = renderMarkdown(`${path}.\n\n\`${path}\`\n\n[Arquivo](${path})`, { sessionId: sid })
      const href = `/sessions/${sid}/arquivo?caminho=${encodeURIComponent(path)}`
      expect(Array.from(dom(html).querySelectorAll('a'), (link) => link.getAttribute('href'))).toEqual([href, href, href])
    },
  )

  it('preserva comandos, URLs e links para cabeçalhos', () => {
    const source = 'https://example.org/arquivo.py\n\n[externo](//example.org/arquivo.py) [seção](#config.py) [Markdown](#config.md)\n\n`cat /tmp/arquivo.py`\n\n```bash\ncat /tmp/arquivo.py\n```'
    const el = dom(renderMarkdown(source, { sessionId: sid }))
    expect(Array.from(el.querySelectorAll('a'), (link) => link.getAttribute('href')))
      .toEqual(['https://example.org/arquivo.py', '//example.org/arquivo.py', '#config.py', '#config.md'])
  })

  it('mantém propriedades em código inline como texto', () => {
    const el = dom(renderMarkdown('`user.name`, `request.json`, `settings.token` e `/usr/bin/python3.13 --version`', { sessionId: sid }))
    expect(el.querySelector('a')).toBeNull()
  })

  it('abre arquivos locais de /mnt/data no leitor de artefatos', () => {
    const el = dom(renderMarkdown('`/mnt/data/relatório.pdf`', { sessionId: sid }))
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/artefatos?nome=relat%C3%B3rio.pdf')
  })

  it('transforma o marcador salvo pelo Codex em um link com o título da visualização', () => {
    const marker = 'visualize{"path":"/mnt/data/propostas/menu lateral.html","title":"Oito propostas <img>"}'
    const el = dom(renderMarkdown(`Compare as versões.\n${marker}\nEscolha a mais clara.`, { sessionId: sid }))
    const link = el.querySelector('a')!
    expect(link.textContent).toBe('Oito propostas <img>')
    expect(link.getAttribute('href')).toBe('/artefatos?nome=propostas%2Fmenu%20lateral.html')
    expect(link.target).toBe('_blank')
    expect(el.querySelector('img')).toBeNull()
    expect(el.textContent).not.toContain('visualize')
    expect(el.querySelectorAll('p')).toHaveLength(3)
  })

  it('preserva marcadores literais em código e recusa referências fora da pasta de artefatos', () => {
    const valid = 'visualize{"path":"/mnt/data/demo.html"}'
    const invalid = 'visualize{"path":"/mnt/data/../segredo.html"}'
    const el = dom(renderMarkdown(`\`\`\`text\n${valid}\n\`\`\`\n\n${invalid}`, { sessionId: sid }))
    expect(el.querySelector('code')?.textContent).toContain(valid)
    expect(el.querySelector('a')).toBeNull()
  })

  it('ignora nomes Unicode inválidos em referências do Codex', () => {
    const invalid = JSON.stringify({ path: '/mnt/data/\uD800.html' })
    const valid = JSON.stringify({ path: '/mnt/data/🧭.html' })
    const el = dom(renderMarkdown(`visualize${invalid}\n\nvisualize${valid}`, { sessionId: sid }))
    expect(Array.from(el.querySelectorAll('a'), (link) => link.getAttribute('href')))
      .toEqual(['/artefatos?nome=%F0%9F%A7%AD.html'])
  })

  it('abre os links sandbox das conversas em uma aba do Maestro', () => {
    const link = dom(renderMarkdown('[Abrir](sandbox:/mnt/data/Pr%C3%A9via%20A.html)', { sessionId: 's1' }))
      .querySelector('a')!
    expect(link.getAttribute('href')).toBe('/artefatos?nome=Pr%C3%A9via%20A.html')
    expect(link.target).toBe('_blank')
    expect(link.rel).toBe('noopener noreferrer')
  })

  it('carrega a imagem embutida só no chat e oferece o link nos demais leitores', () => {
    const source = '![Comparação](sandbox:/mnt/data/demo.png)'
    const chat = dom(renderMarkdown(source, { sessionId: 's1', inlineArtifacts: true }))
    const image = chat.querySelector('img')!
    expect(image.getAttribute('data-artifact-image')).toBe('demo.png')
    expect(image.hasAttribute('src')).toBe(false)
    const reader = dom(renderMarkdown(source, { sessionId: 's1', reader: true }))
    expect(reader.querySelector('img')).toBeNull()
    expect(reader.querySelector('a')?.textContent).toBe('Comparação')
    expect(reader.querySelector('a')?.getAttribute('href')).toBe('/artefatos?nome=demo.png')
  })

  it('mantém links sandbox inválidos ou fora das conversas sem navegação externa', () => {
    expect(dom(renderMarkdown('[Abrir](sandbox:/mnt/data/demo.html)')).querySelector('a[href]')).toBeNull()
    for (const href of [
      'sandbox:/etc/passwd', 'sandbox:/mnt/data/%2e%2e%2fsegredo.html', 'SANDBOX:/mnt/data/../segredo',
      'sandbox:/mnt/data/%5csegredo', 'sandbox:/mnt/data/%00.html', 'sandbox:/mnt/data/.oculto',
    ]) {
      expect(dom(renderMarkdown(`[Abrir](${href})`, { sessionId: 's1' })).querySelector('a[href]')).toBeNull()
    }
  })
})
