'use strict';

// Follow the same disclosure controls as a desktop or touch user.
async function reveal(page,selector){
  const link=page.locator(selector).first();
  await link.waitFor({state:'attached'});
  if(await page.locator('#rail-open').isVisible())await page.click('#rail-open');
  if(!await link.isVisible()){
    await link.locator('xpath=ancestor::*[contains(@class,"nav-group")]').locator('.nav-caption').click();
  }
  await link.waitFor({state:'visible'});
  return link;
}
function clickIn(page){
  return async selector=>{
    const inside=selector.startsWith('[data-nav=')||selector==='#rail [data-action=new]';
    const target=inside?await reveal(page,selector):page.locator(selector).first();
    await target.click();
  };
}
module.exports={clickIn,reveal};
