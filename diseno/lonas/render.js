// Renderiza los HTML de generar_lonas.py: vista previa (1 px = 1 mm) y archivo de imprenta (3x ≈ 76 dpi a tamaño real).
const { chromium } = require('playwright'); const path = require('path'); const fs = require('fs');
(async () => {
  const b = await chromium.launch();
  for (const [scale, suf] of [[1, ''], [3, '-imprenta-2400x5400']]) {
    const pg = await b.newPage({ viewport: { width: 800, height: 1800 }, deviceScaleFactor: scale });
    for (const f of fs.readdirSync(__dirname).filter(f => f.startsWith('_lona-') && f.endsWith('.html'))) {
      if (scale > 1 && f.includes('guias')) continue;
      await pg.goto('file://' + path.join(__dirname, f)); await pg.waitForTimeout(400);
      await pg.screenshot({ path: path.join(__dirname, f.slice(1).replace('.html', suf + '.png')) });
    }
  }
  await b.close();
})();
