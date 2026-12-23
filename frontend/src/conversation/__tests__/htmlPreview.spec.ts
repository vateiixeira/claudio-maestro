import { describe, expect, it, vi } from 'vitest'
import { localPath, prepareHtmlPreview } from '../htmlPreview'

const files: Record<string, string> = {
  '/p/site/img/a b.png': 'A',
  '/p/fora.png': 'F',
  '/p/site/css/pagina.css': '@import "base.css"; h1 { background: url(../img/a%20b.png) } h2 { background: url(https://exemplo.com/x.png) }',
  '/p/site/js/app.js': 'document.title = "</script>"',
  '/p/site/js/depois.js': 'depois()',
  '/p/site/video.mp4': 'V',
  '/p/site/css/base.css': '@import "pagina.css"; p { color: red }',
}
const read = vi.fn(async (path: string) => {
  if (!(path in files)) throw new Error('404')
  return new Blob([files[path]!])
})
const A = `data:image/png;base64,${btoa('A')}`

async function prepare(html: string, scripts = false, path = '/p/site/index.html') {
  read.mockClear()
  const { html: out } = await prepareHtmlPreview(html, { path, scripts, read, href: (file) => `http://app/ver?caminho=${encodeURIComponent(file)}` })
  return new DOMParser().parseFromString(out, 'text/html')
}

describe('localPath', () => {
  it('resolve o endereço a partir da pasta do arquivo', () => {
    expect(localPath('img/a%20b.png?v=1#x', '/p/site/index.html')).toBe('/p/site/img/a b.png')
    expect(localPath('../fora.png', '/p/site/index.html')).toBe('/p/fora.png')
    expect(localPath('/p/fora.png', '/p/site/index.html')).toBe('/p/fora.png')
    expect(localPath('file:///p/fora.png', '/p/site/index.html')).toBe('/p/fora.png')
    expect(localPath('a.png', 'docs/index.html')).toBe('docs/a.png')
    expect(localPath('a.png', 'index.html')).toBe('a.png')
    expect(localPath('a.png', '~/docs/index.html')).toBe('~/docs/a.png')
  })

  it('não trata como arquivo local o que tem outro endereço', () => {
    for (const ref of ['', '#fim', '?q=1', 'https://exemplo.com/a.png', '//exemplo.com/a.png', 'data:image/png;base64,AA', 'javascript:alert(1)', 'java\nscript:alert(1)', 'file://servidor/a.png']) {
      expect(localPath(ref, '/p/site/index.html'), ref).toBeNull()
    }
  })
})

describe('prepareHtmlPreview', () => {
  it('embute as imagens locais e lê cada arquivo uma vez só', async () => {
    const page = await prepare('<img src="img/a b.png"><img src="img/a%20b.png" srcset="img/a%20b.png 2x, ../fora.png 3x"><p style="background: url(\'img/a%20b.png\')"></p>')
    const [first, second] = page.querySelectorAll('img')
    expect(first!.getAttribute('src')).toBe(A)
    expect(second!.getAttribute('src')).toBe(A)
    expect(second!.getAttribute('srcset')).toBe(`${A} 2x, data:image/png;base64,${btoa('F')} 3x`)
    expect(page.querySelector('p')!.getAttribute('style')).toContain(A)
    expect(read).toHaveBeenCalledTimes(2)
  })

  it('embute a folha de estilo com o que ela importa, sem entrar em ciclo', async () => {
    const page = await prepare('<link rel="stylesheet" href="css/pagina.css" media="screen">')
    expect(page.querySelector('link')).toBeNull()
    const style = page.querySelector('style')!
    expect(style.getAttribute('media')).toBe('screen')
    expect(style.textContent).toContain(`url("${A}")`)
    expect(style.textContent).toContain('url(https://exemplo.com/x.png)')
    expect(style.textContent).toContain('p { color: red }')
    expect(style.textContent).not.toContain('@import')
  })

  it('mantém a página quando um arquivo falta e não lê tipos que não são imagem', async () => {
    const page = await prepare('<h1>Oi</h1><img src="sumiu.png"><img src="segredo.env"><img src="https://exemplo.com/a.png">')
    expect(page.querySelector('h1')!.textContent).toBe('Oi')
    expect([...page.querySelectorAll('img')].map((image) => image.getAttribute('src'))).toEqual(['sumiu.png', 'segredo.env', 'https://exemplo.com/a.png'])
    expect(read.mock.calls.map(([path]) => path)).toEqual(['/p/site/sumiu.png'])
  })

  it('abre os links em outra aba, mantém as âncoras e desliga os endereços perigosos', async () => {
    const page = await prepare('<a href="outra.html#x">1</a><a href="#fim">2</a><a href="https://exemplo.com/">3</a><a href="javascript:alert(1)">4</a><a name="fim">5</a>')
    const links = [...page.querySelectorAll('a')]
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      `http://app/ver?caminho=${encodeURIComponent('/p/site/outra.html')}`, 'about:srcdoc#fim', 'https://exemplo.com/', null, null,
    ])
    expect(links.map((link) => link.getAttribute('target'))).toEqual(['_blank', null, '_blank', null, null])
    expect(links[0]!.getAttribute('rel')).toBe('noopener noreferrer')
  })

  it('embute o vídeo e o áudio da página', async () => {
    const page = await prepare('<video src="video.mp4"></video><audio><source src="video.mp4"></audio>')
    const video = `data:video/mp4;base64,${btoa('V')}`
    expect(page.querySelector('video')!.getAttribute('src')).toBe(video)
    expect(page.querySelector('source')!.getAttribute('src')).toBe(video)
  })

  it('só lê os scripts da pasta quando a pessoa manda rodar', async () => {
    const html = '<script defer src="js/depois.js"></script><script src="js/app.js"></script><script src="https://cdn.exemplo.com/x.js"></script><p>Oi</p>'
    const still = await prepare(html)
    expect(read).not.toHaveBeenCalled()
    expect(still.querySelectorAll('script[src]')).toHaveLength(3)

    const running = await prepare(html, true)
    const scripts = [...running.querySelectorAll('script')]
    expect(scripts.map((script) => script.getAttribute('src'))).toEqual([null, null, 'https://cdn.exemplo.com/x.js', null])
    expect(scripts[1]!.textContent).toBe('document.title = "<\\/script>"')
    // `defer` waits for the page, and an inline script does not: it goes to the end.
    expect(scripts[3]!.textContent).toBe('depois()')
    expect(running.querySelector('p')!.textContent).toBe('Oi')
  })

  it('diz se a página tem script', async () => {
    const source = { path: '/p/a.html', scripts: false, read, href: String }
    expect((await prepareHtmlPreview('<h1>Oi</h1><script type="application/json">{}</script>', source)).hasScripts).toBe(false)
    expect((await prepareHtmlPreview('<script>1</script>', source)).hasScripts).toBe(true)
    expect((await prepareHtmlPreview('<button onclick="x()">x</button>', source)).hasScripts).toBe(true)
  })
})
