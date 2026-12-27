# Postman

*Run your Postman collections from Velune.*

## Collections in your project

Export a collection from Postman into the project folder, or into a folder named `postman`. This needs no Postman account:

```text
run shop.postman_collection.json with the local environment
```

Velune finds files ending in `.postman_collection.json` and `.postman_environment.json`.

## Collections in your Postman account

The Postman app does not let other programs read it, so Velune reads your collections from Postman's website with an API key. Create one in Postman under **Settings > API keys**, then save it once:

```text
/resource connect postman
```

The key is encrypted, and the model never sees it. After that, ask in plain words:

```text
which Postman collections do I have?
import the Shop API collection and run it against my local server
```

Velune contacts Postman only for such a request or when you connect, and it changes nothing in your account.

## What is imported

| Imported | Left out, and listed for you |
| --- | --- |
| Requests, folders, headers and bodies | Scripts and tests |
| Variables, path variables such as `:id`, and an environment | File uploads |
| Bearer and API key logins that use a `{{variable}}` | Variables that look secret, such as a password or token |

From your Postman account, secret values written inside a request are left out too. In a file you exported yourself, those in a request body or address stay, so check the file before you share it.

Save a missing secret with `/resource configure http <name>`. [HTTP APIs](http.md) explains how to use it.

## What needs your approval

| Action | Manual | Plan | Auto |
| --- | --- | --- | --- |
| List workspaces, collections and environments | allowed | allowed | allowed |
| Import a collection into the project | asks | refused | allowed |
| Run a collection | See [HTTP APIs](http.md#what-needs-your-approval) | | |

## Related

[/resource](../slash-commands/resource.md) · [HTTP APIs](http.md)
