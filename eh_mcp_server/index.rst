=================================
Connect your AI assistant to Odoo
=================================

This module turns your Odoo into a native `Model Context Protocol
<https://modelcontextprotocol.io>`_ server. Your AI assistant talks to one web
address inside your Odoo, using one key. There is **nothing to install from us**
on your computer, no Python package, no plugin. You only tell your AI app the
address and the key.

Works with Odoo 16, 17, 18 and 19. Free.

If you are not technical, do not worry. Follow the steps for your app and your
operating system word for word. It takes about five minutes.

What you need (two things)
==========================

1. **Your MCP address** - your Odoo web address with ``/mcp`` on the end.
2. **Your API key** - a secret key you create once inside Odoo.

That is all. The rest is copy and paste.

Step 1 - Get your address and your key (do this once, in Odoo)
==============================================================

1. In Odoo, open the **MCP Server** app in the top menu.
2. Go to **Enabled Models**, add the models your assistant may use (for example
   ``res.partner`` for contacts, ``sale.order`` for sales orders), and tick the
   actions it may do (read, create, update, delete). Nothing is shared until you
   enable it here. Then go to **Configuration** and turn the master switch on.
3. Go to **Connect AI Assistant**, type a name (for example "My laptop"), and
   click **Generate Key**. Copy the key straight away and keep it safe - it is
   shown only once. This screen also shows your MCP address.

Your MCP address looks like ``https://your-company.odoo.com/mcp`` - it is simply
the web address you use to log in to Odoo, with ``/mcp`` added. It must start
with ``https`` and must not have a slash after ``mcp``.

**Quick sanity check (optional):** paste your MCP address into a web browser and
press Enter. You should see a short technical error message or be asked to log
in. That is normal and good - it means the address is alive. If you get "page
not found", the address is wrong.

Step 2 - Which app should you use?
==================================

Any MCP app works. But some accept your key directly (easiest), and a couple can
only sign in a different way (OAuth) and cannot use the key from Step 1.

.. list-table::
   :header-rows: 1
   :widths: 30 18 26 26

   * - Your AI app
     - How hard
     - Needs Node.js?
     - Works with your API key?
   * - **Claude Code** (command line)
     - Easiest
     - No
     - Yes
   * - **Cursor**
     - Easy
     - No
     - Yes
   * - **VS Code** (with Copilot)
     - Easy
     - No
     - Yes
   * - **n8n** (automation, no code)
     - Easy
     - No
     - Yes
   * - **Claude Desktop**
     - Medium
     - Yes (small extra step)
     - Yes, through a bridge
   * - **ChatGPT**
     - Not with a key
     - No
     - No - sign-in is OAuth only

**Our advice for a non-technical setup, on Windows, Mac or Linux:** pick
**Claude Code**, **Cursor**, or **VS Code**. All three take your address and key
directly, with nothing extra to install.

.. note::

   Everywhere below, "Linux" covers Ubuntu and Debian (the steps are the same).
   Where a command needs a terminal, on Ubuntu/Debian press ``Ctrl+Alt+T`` to
   open one.

Step 3 - Connect your app
=========================

In every snippet below, change only two things: ``your-company.odoo.com`` (to
your real Odoo address) and ``YOUR_API_KEY`` (to the key from Step 1).

Claude Code
-----------

*Command line. Same on Windows, Mac and Linux. No Node.js.*

1. Open a terminal:

   - **Windows:** click Start, type ``PowerShell``, press Enter.
   - **Mac:** press ``Cmd+Space``, type ``Terminal``, press Enter.
   - **Linux:** press ``Ctrl+Alt+T``.

2. Type this one line (change the address and key), then press Enter:

   .. code-block:: text

      claude mcp add --transport http odoo https://your-company.odoo.com/mcp --header "Authorization: Bearer YOUR_API_KEY"

3. Start Claude Code by typing ``claude`` and pressing Enter, then type ``/mcp``
   and press Enter. You should see **odoo** listed as connected.

To make it available in every folder (not just the current one), add
``--scope user`` right after ``add``.

Cursor
------

*Menu based. No Node.js.*

1. Open Cursor. Open its settings:

   - **Windows / Linux:** click the gear icon at the top right.
   - **Mac:** menu bar > **Cursor** > **Settings** > **Cursor Settings**.

2. In the left list click **Tools & MCP**, then click **New MCP Server**. A file
   called ``mcp.json`` opens.
3. Delete anything in that file, paste this, and change the two values:

   .. code-block:: json

      {
        "mcpServers": {
          "odoo": {
            "url": "https://your-company.odoo.com/mcp",
            "headers": { "Authorization": "Bearer YOUR_API_KEY" }
          }
        }
      }

4. Save the file (``Ctrl+S``, or ``Cmd+S`` on Mac). Go back to **Tools & MCP**;
   you should see **odoo** with a green dot. If not, click the small refresh icon
   next to it.

MCP works on all Cursor plans, including the free one. (On company
Business/Enterprise accounts an administrator may need to allow the server, or
switch on "Enable MCP Servers" in settings first.)

The file lives here if you ever need it: ``~/.cursor/mcp.json`` (on Windows,
``C:\Users\<YourName>\.cursor\mcp.json``).

VS Code
-------

*With GitHub Copilot in agent mode. No Node.js.*

1. Make sure VS Code is up to date and you are signed in to GitHub Copilot
   (account icon, bottom left).
2. Open the Command Palette: ``Ctrl+Shift+P`` (Mac: ``Cmd+Shift+P``). Type
   ``MCP: Add Server`` and press Enter.
3. Choose **HTTP**. For the URL type ``https://your-company.odoo.com/mcp``. For
   the name type ``odoo``. Choose **Global** (available everywhere) or
   **Workspace** (this project only).
4. VS Code opens an ``mcp.json`` file. Replace its contents with this:

   .. code-block:: json

      {
        "inputs": [
          { "type": "promptString", "id": "odoo-api-key", "description": "Odoo MCP API Key", "password": true }
        ],
        "servers": {
          "odoo": {
            "type": "http",
            "url": "https://your-company.odoo.com/mcp",
            "headers": { "Authorization": "Bearer ${input:odoo-api-key}" }
          }
        }
      }

5. Save the file. Click the small **Start** link that appears above ``odoo``.
   When the box pops up asking for the API key, paste your key and press Enter.
   (This keeps the key out of the file, which is safer.)
6. Open Copilot Chat, switch the mode dropdown from **Ask** to **Agent**, and
   make sure the odoo tools are ticked in the tools list. Tools only run in
   **Agent** mode.

The ``type: "http"`` line is required - without it VS Code thinks it is a local
program and fails.

n8n
---

*No-code automation. Done entirely in the n8n screen. No Node.js.*

1. Open n8n in your browser and open (or create) a workflow with an **AI Agent**
   node (the AI Agent also needs a Chat Model and a trigger connected to it).
2. Under the AI Agent node, click the **+** next to **Tool**, search
   ``MCP Client``, and add the built-in **MCP Client Tool** node. (Use the
   built-in one; you do not need any community add-on.) This needs n8n version
   **1.104.0 or newer**.
3. Set **Server Transport** to **HTTP Streamable** (not the deprecated SSE).
4. In **Endpoint**, paste ``https://your-company.odoo.com/mcp``.
5. Set **Authentication** to **Bearer**. Click **Select Credential** >
   **Create New Credential**, and in **Bearer Token** paste your key **only** -
   just ``YOUR_API_KEY``, not the word "Bearer". n8n adds "Bearer" for you.
   (Typing "Bearer" here causes a "Bearer Bearer" error and a 401.)
6. Leave **Tools to Include** on **All**, then click **Execute step**. You should
   see the Odoo tools listed with no error. Save the workflow.

If Bearer does not work, change **Authentication** to **Header**, then set header
name ``Authorization`` and value ``Bearer YOUR_API_KEY`` (or name ``X-API-Key``
and value ``YOUR_API_KEY``).

Claude Desktop
--------------

*Needs a small free helper called Node.js, because Claude Desktop's config file
can only talk to programs on your computer, not to a web address directly. The
helper (mcp-remote) forwards it to your Odoo.*

1. Install Node.js first - see `Node.js (only for Claude Desktop)`_ below.
2. Open Claude Desktop. Open its config file: menu **Claude** > **Settings** >
   **Developer** tab > **Edit Config**. A file called
   ``claude_desktop_config.json`` opens.
3. Delete anything in it, paste this, and change the two values:

   .. code-block:: json

      {
        "mcpServers": {
          "odoo": {
            "command": "npx",
            "args": [
              "-y", "mcp-remote",
              "https://your-company.odoo.com/mcp",
              "--header", "Authorization:${AUTH_HEADER}"
            ],
            "env": { "AUTH_HEADER": "Bearer YOUR_API_KEY" }
          }
        }
      }

   (The key is put in ``env`` on purpose. On Windows the plainer
   ``"Authorization: Bearer ..."`` form can break because of a space, so use
   exactly the form above - it works on every system.)

4. Save the file. Then **fully quit** Claude Desktop - not just close the window.
   On Windows, right-click its icon near the clock and choose Quit. On Mac, press
   ``Cmd+Q``. Then open it again.
5. In a chat, click the tools icon in the message box; the Odoo tools should
   appear. The very first time can take about 15 seconds while the helper
   downloads.

The config file lives here if you need it:

- **Windows:** ``%APPDATA%\Claude\claude_desktop_config.json``
- **Mac:** ``~/Library/Application Support/Claude/claude_desktop_config.json``
- **Linux:** ``~/.config/Claude/claude_desktop_config.json``

Claude Desktop also has a **Connectors** screen where you can paste a web address
directly, but that screen only signs in with OAuth and has no place for an API
key, so use the file method above for key-based setup.

ChatGPT
-------

Honest note: as of 2026, ChatGPT can connect to a remote MCP address, but its
connector screen only signs in with **OAuth** - there is **no field for an API
key** or an "Authorization: Bearer" header. So the key from Step 1 does not fit
ChatGPT, and the Node.js bridge does not help here either (ChatGPT cannot run a
program on your computer). Custom connectors also need a paid ChatGPT plan and
Developer mode. **If you want to use ChatGPT, ask us about enabling OAuth on your
server.** Otherwise, use Claude Code, Cursor, or VS Code.

Node.js (only for Claude Desktop)
=================================

You only need this if you are setting up Claude Desktop (or another app that uses
the ``npx mcp-remote`` bridge). The apps we recommend for beginners do **not**
need it.

- **Windows:** go to https://nodejs.org, download the **LTS** version (a ``.msi``
  file), double-click it, and click Next/Install through it (say Yes to any
  Windows pop-up). To check it worked: open Command Prompt and type
  ``npx --version`` - a number means success.
- **Mac:** go to https://nodejs.org, download the **LTS** version (a ``.pkg``
  file), open it, and click through the installer (it asks for your Mac
  password). To check: open Terminal and type ``npx --version``.
- **Linux (Ubuntu/Debian):** open a terminal and run
  ``sudo apt update && sudo apt install -y nodejs npm``. To check: type
  ``npx --version``. (If you need the newest version, follow the official
  instructions at https://nodejs.org.)

Always pick the version marked **LTS**, not "Current". After installing, close
and reopen your terminal and your AI app.

Troubleshooting
===============

.. list-table::
   :header-rows: 1
   :widths: 30 35 35

   * - What you see
     - What it usually means
     - What to do
   * - **401 / Unauthorized**
     - Wrong, expired, or revoked key
     - Make a fresh key in Step 1 and paste it again
   * - **"Bearer Bearer" or 401 in n8n**
     - You typed "Bearer" in the token box
     - Put the key **only** in the Bearer Token box
   * - **Connection failed** (Claude Code)
     - Address or key wrong
     - Re-check the address and key; there is no other sign-in
   * - **No field for a key** in the app
     - You picked an OAuth-only app
     - Use Claude Code, Cursor, or VS Code instead
   * - **"npx not recognized"**
     - Node.js not installed, or terminal not reopened
     - Install Node.js, then close and reopen the terminal
   * - **Nothing happens after editing the file**
     - App did not reload
     - Claude Desktop: fully quit and reopen. Cursor/VS Code: click refresh/Start
   * - **"not enabled for ..."**
     - That model or action is off in Odoo
     - Enable it in **MCP Server > Enabled Models**
   * - **503**
     - The master switch is off
     - Turn it on in **MCP Server > Configuration**

Good to know
============

- Your assistant acts as the key's own Odoo user, so it can only see and do what
  that user is allowed to, on top of the models you enabled.
- Nothing is shared until you enable it. Serve Odoo over ``https``, and rotate
  keys now and then.
- Want tighter control (hide specific fields, limit to one company, require
  confirmation before writes, run reports, OAuth sign-in)? Add the free
  **MCP Server Pro** module.

----

Support: info@erpheritage.com.au . License: OPL-1 . Odoo 16, 17, 18, 19.
