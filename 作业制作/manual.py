from pathlib import Path
from browser import browser
import base64
with browser(Path('manual.html')) as (send,js,snap):
 send('Emulation.setEmulatedMedia',media='print')
 print(js("Array.from(document.querySelectorAll('section')).map(p=>[p.clientHeight,p.scrollHeight,p.lastElementChild.getBoundingClientRect().top-p.lastElementChild.previousElementSibling.getBoundingClientRect().bottom])"))
 doc=send('Page.printToPDF',printBackground=True,preferCSSPageSize=True,displayHeaderFooter=False,marginTop=0,marginBottom=0,marginRight=0,marginLeft=0)
 Path('manual.pdf').write_bytes(base64.b64decode(doc['data']))
