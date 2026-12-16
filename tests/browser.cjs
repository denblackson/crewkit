const {chromium}=require(process.cwd()+'/client/node_modules/playwright');
(async()=>{let b=await chromium.launch();try{
let page=await b.newPage();await page.setContent('<button onclick="this.textContent=\'Done\'">Run</button>');await page.keyboard.press('Tab');await page.keyboard.press('Enter');await page.getByRole('button',{name:'Done'}).waitFor({timeout:3000});await page.screenshot({path:'.ai/artifacts/crewkit-browser.png'});console.log('PASS',b.version())
}finally{await b.close()}})()
