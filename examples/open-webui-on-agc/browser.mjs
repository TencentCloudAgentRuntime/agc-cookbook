import assert from "node:assert/strict";
import {readFile, writeFile} from "node:fs/promises";
import {chromium} from "playwright-core";

const [base, dir, key, mode = "first", machine = "terminal-" + key] = process.argv.slice(2);
assert.ok(base && dir && key);
const csv = key === "b" ? "category,amount\nbooks,3\nbooks,9\nstationery,2\n"
  : "category,amount\nbooks,7\nbooks,5\nstationery,4\n";
const expected = key === "b" ? "category,total\nbooks,12\nstationery,2\n"
  : "category,total\nbooks,12\nstationery,4\n";
const path = routes => base + "/api/v1/machines/" + machine + routes;
const browser = await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true});
const ctx = await browser.newContext({locale:"en-US", viewport:{width:1540,height:1000}, acceptDownloads:true});
const page = await ctx.newPage();
try {
  await page.goto(base, {waitUntil:"domcontentloaded",timeout:45000});
  const password = (await readFile(dir + "/" + key + ".password","utf8")).trim();
  await page.locator('#email').first().fill(key + "@example.com",{timeout:40000});
  await page.locator('input[type="password"]').first().fill(password);
  await page.getByRole("button",{name:/^Sign in$/i}).click();
  await page.waitForFunction(() => !!localStorage.getItem("token"),undefined,{timeout:35000});
  const token = await page.evaluate(() => localStorage.getItem("token"));
  const headers = {Authorization:"Bearer " + token};
  if (mode === "first") {
    const upload = await ctx.request.post(path("/files/upload?directory=/home/user"), {headers,
      multipart:{file:{name:"sales.csv",mimeType:"text/csv",buffer:Buffer.from(csv)}}});
    assert.equal(upload.status(),200,"upload through WebUI proxy");
  } else {
    const chat = (await readFile(dir + "/" + key + ".chat","utf8")).trim();
    await page.goto(base + "/c/" + chat,{waitUntil:"domcontentloaded"});
    await page.locator("#chat-input[contenteditable], #chat-input [contenteditable]").first().waitFor({timeout:30000});
  }
  const editor = page.locator("#chat-input[contenteditable], #chat-input [contenteditable], [contenteditable=true]").first();
  await editor.waitFor({timeout:35000});
  const workspaceName = "Workspace " + key.toUpperCase();
  if (!await page.getByRole("button",{name:workspaceName,exact:true}).first().isVisible()){
    await page.getByRole("button",{name:/^Machine$|^Unavailable machine$/i}).first().click({timeout:18000});
    await page.getByRole("menuitemradio",{name:workspaceName}).click();
  }
  const message = mode === "first" ? "AGC_SUMMARY Sum sales.csv by category and save summary.csv on this machine."
    : "AGC_RESUME Use the same sales.csv on this machine and regenerate summary.csv.";
  const success = page.getByText("AGC_WORKSPACE_OK",{exact:false});
  const beforeSuccesses = await success.count();
  const generation = page.waitForResponse(
    r=>r.url().includes("/api/chat/completions")&&r.request().method()==="POST",{timeout:40000});
  await editor.fill(message);
  await page.locator("#send-message-button").click();
  const response = await generation;
  const payload = response.request().postDataJSON();
  assert.equal(payload.machine_id ?? payload.terminal_id, machine);
  assert.equal(response.status(),200);
  await page.waitForURL(url => /\/c\/[a-f0-9-]{36}$/.test(url.pathname), {timeout:20000});
  const chat = payload.chat_id || new URL(page.url()).pathname.split("/").at(-1);
  assert.match(chat, /^[a-f0-9-]{36}$/);
  await success.nth(beforeSuccesses).waitFor({timeout:65000});
  const read = await ctx.request.get(path("/files/view?path=/home/user/summary.csv"),{headers});
  assert.equal(read.status(),200);
  assert.equal(await read.text(),expected,"byte-for-byte result through the WebUI file endpoint");
  if (mode === "first") await writeFile(dir + "/" + key + ".chat",chat+"\n",{mode:0o600});
  else assert.equal(chat,(await readFile(dir + "/" + key + ".chat","utf8")).trim());
  console.log(key,mode,"browser chat used",machine,"and returned distinct CSV data. Chat continuity asserted.");
} catch(e) {
  console.log("UI controls", await page.getByRole("button").evaluateAll(
    list=>list.slice(0,28).map(x=>x.getAttribute("aria-label")||x.title||x.innerText)).catch(()=>[]));
  console.log("UI text", await page.locator("body").innerText({timeout:1000}).then(s=>s.slice(0,450)).catch(()=>""));
  throw e;
} finally {
  await browser.close();
}
