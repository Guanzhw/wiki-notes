"""Optional offline browser smoke test for all report states, including responsive breakpoints."""

import argparse
from pathlib import Path
import shutil

# Rendering is intentionally separate from the dependency-free numeric verification.
from playwright.sync_api import sync_playwright


PROBE = r"""() => {
 const get=id=>document.getElementById(id);
 function* values(id) {
  const el=get(id);
  if(get(id+'-box').hidden){yield;return;}
  if(!el.options.length)throw Error('Empty control '+id);
  for(const o of [...el.options]){
   el.value=o.value;
   el.dispatchEvent(new Event('change'));
   yield;
  }
 }
 let states=0;
 for(const button of get('nav').children){
  button.click();
  for(const v of values('variant'))for(const m of values('measure'))for(const b of values('budget')){
   const table=document.querySelector('table'), block=get('table');
   const title=[get('heading').textContent,get('budget').value,innerWidth].join(' / ');
   if(!table.tBodies[0].rows.length||!table.tHead.rows.length)throw Error('Empty view '+title);
   if(/undefined|NaN|Infinity/.test(block.textContent))throw Error('Missing data '+title);
   if(document.documentElement.scrollWidth>innerWidth+1||block.scrollWidth>block.clientWidth+1)
     throw Error('Page overflow '+title);
   for(const r of table.tBodies[0].rows){
    if(r.cells.length!==table.tHead.rows[0].cells.length)throw Error('Column mismatch '+title);
    for(const c of r.cells)if(c.scrollWidth>c.clientWidth+2)throw Error('Truncated '+title+' '+c.textContent);
   }
   states++;
  }
 }
 return states;
}"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    source = args.file.read_text()
    errors, requests = [], []
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=shutil.which("chromium"))
        counts = set()
        try:
            for i, width in enumerate((320, 414, 490, 491, 820, 860, 861, 945, 946, 1024, 1100, 1101, 1220)):
                page = browser.new_page(
                    viewport={"width": width, "height": 910},
                    color_scheme="dark" if i % 2 else "light",
                    offline=True,
                )
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("request", lambda req: requests.append(req.url))
                page.set_content(source)
                page.evaluate("document.fonts.ready")
                counts.add(page.evaluate(PROBE))
                page.close()
            assert not errors and not requests, (errors, requests)
            (views,) = counts
            assert views
            print("PASS", views, "states at each of 13 widths, no network requests")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
