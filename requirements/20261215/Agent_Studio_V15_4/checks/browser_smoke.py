"""Optional local browser test. Requires Playwright and a working local Chromium installation."""
from pathlib import Path
import os,re
from playwright.sync_api import sync_playwright, expect
ROOT = Path(__file__).resolve().parents[1]

def browser_check(browser):
    page=browser.new_page(viewport={'width':1440,'height':970},offline=True)
    errors=[]
    page.on('pageerror',lambda err:errors.append(str(err)))
    page.set_default_timeout(6000)
    page.goto((ROOT/'index.html').as_uri())
    def action(a):return page.locator('button[data-act="'+a+'"]').first
    def c(name):return page.locator('[data-ti="'+name+'"]')
    def message(text):
        c('text').fill(text)
        c('send').click()
    action('guide').click()
    menu=page.locator('select[aria-label="Reading topic"]')
    expect(menu.locator('option')).to_have_count(47)
    for i in range(20):
        menu.select_option(index=i)
        expect(page.locator('#reader15 article h1').first).to_be_visible()
        page.locator('#reader15 #detail').click()
        expect(page.locator('#reader15 article')).not_to_be_empty()
    page.locator('#reader15 #tryInput').click()
    expect(c('status')).to_contain_text('default is 1.')
    message('Run this graph')
    expect(c('confirm')).to_be_disabled()
    expect(c('status')).to_contain_text('integer')
    message('17')
    c('confirm').click()
    expect(c('trace')).to_contain_text(re.compile(r'Run 1 .*completed.*17'))
    page.locator('#reader15 #hide').click()
    expect(page.locator('#inspector')).to_contain_text('Run Time input')
    action('design').click()
    action('guide').click()
    c('sync').click()
    expect(c('status')).to_contain_text('default is 1.')
    c('mode').select_option('design')
    message('Set the default to 17')
    c('discard').click()
    expect(c('status')).to_contain_text('default is 1.')
    message('Set the default to 17')
    c('confirm').click()
    expect(c('trace')).to_contain_text('No run started')
    expect(c('status')).to_contain_text('default is 17.')
    message('Set the default to 9')
    page.locator('#reader15 #hide').click()
    action('undo').click()
    action('guide').click()
    c('confirm').click()
    expect(c('status')).to_contain_text('draft changed')
    c('sync').click()
    expect(c('status')).to_contain_text('default is 1.')
    page.locator('#reader15 #map153').click()
    page.locator('#reader15 .fm153 input').fill('DAT-05')
    expect(page.locator('#reader15 .fm153 details:visible')).to_have_count(1)
    expect(page.locator('#reader15 .fm153 details:visible summary')).to_contain_text('H01')
    page.locator('#reader15 #demo153').click()
    expect(page.locator('#reader15 [data-rh="kind"] option')).to_have_count(7)
    if errors:raise RuntimeError(errors)
    page.close()
    print('PASS · Chromium page smoke test. No product decision is implied.')

if __name__=='__main__':
    with sync_playwright() as pw:
        config={'executable_path':os.environ['CHROMIUM_BIN']} if os.getenv('CHROMIUM_BIN') else {}
        browser=pw.chromium.launch(**config)
        try:browser_check(browser)
        finally:browser.close()
