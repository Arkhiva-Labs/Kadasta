// Executed by run.mjs, which installs the public Ego SDK helpers.
const task = await taskSpace('Independent bridge example');
const page = task.page('p1');
await page.goto('data:text/html,<title>Bridge example</title><h1>Hello the maintainer</h1><button>Continue</button>');
console.log(await page.snapshot({ scope: 'full_page' }));
await task.finish({ keep: [] });
