# HTTP APIs

*Send requests, check answers and test whole APIs, without another program.*

## Try it

Requests to a public address need no setup:

```text
call https://api.github.com/zen and show me the answer
test the login on my local API
```

## Set up your API

Name your API's address once, so that you can use short paths and saved credentials:

```toml
[resources.http]
trusted_origins = ["http://localhost:5000"]

[resources.http.environments.development]
base_url = "http://localhost:5000"
variables = { api_version = "v1" }
secret_variables = { demo_password = "demo-password" }
auth = "dev-token"
```

Then save the secrets. They are encrypted, and the file only holds their names:

```text
/resource configure http dev-token       # type: bearer
/resource configure http demo-password   # type: secret
```

| Credential type | What is sent |
| --- | --- |
| `bearer` | `Authorization: Bearer …` |
| `basic` | A user name and password |
| `api_key_header` | A header, `X-API-Key` unless you choose another |
| `api_key_query` | Part of the address. Avoid it if you can: addresses end up in logs |
| `oauth2_client_credentials` | A token that Velune fetches and renews |
| `secret` | Nothing by itself. It fills in a `secret_variables` entry |

Each credential belongs to one address and is never sent anywhere else, not even after a redirect. Logins that need a browser are not supported.

## Checks

Say what you expect, and Velune compares it exactly:

```text
status == 200                 status in 200-299
json data.id exists           json data.status == active
json data.count >= 1          json data.items type array
header content-type contains application/json
body contains welcome         duration < 500
```

## Collections

A collection is a list of requests that run in order. It is a file in `.velune/api/collections/`:

```json
{
  "format": "velune-api-collection/1",
  "name": "login-check",
  "environment": "development",
  "variables": { "email": "demo@example.com" },
  "requests": [
    {
      "id": "login",
      "name": "Log in",
      "method": "POST",
      "url": "{{base_url}}/auth/login",
      "body": { "json": { "email": "{{email}}", "password": "{{demo_password}}" } },
      "assertions": ["status == 200", "json data.token exists"],
      "extract": [{ "var": "token", "json": "data.token", "secret": true }]
    },
    {
      "id": "me",
      "name": "Who am I",
      "method": "GET",
      "url": "{{base_url}}/me",
      "headers": { "Authorization": "Bearer {{token}}" },
      "assertions": ["status == 200"]
    }
  ]
}
```

`extract` keeps a value for the next requests. You approve all requests of a collection together, before the first one is sent.

Velune can import the requests of a Postman collection (v2.1), but not its scripts, tests or credentials. It lists what it left out.

## OpenAPI

Velune can load an OpenAPI 3.0 or 3.1 file, search it and check a request against it before sending. YAML files need the `velune-cli[api]` [extra](../getting-started/optional-extras.md). Swagger 2.0 is not supported.

## What needs your approval

| Request | Manual | Plan | Auto |
| --- | --- | --- | --- |
| Reads from a trusted address | allowed | allowed | allowed |
| Reads from another address | asks | asks | allowed |
| Changes at a trusted address (POST, PUT, PATCH) | asks | refused | allowed |
| Changes at another address | asks | refused | asks |
| DELETE | asks | refused | asks |
| Changes in an environment with `production = true` | asks | refused | asks |
| Private addresses you did not list, and cloud password services | refused | refused | refused |

Your own computer (`localhost`) can be reached without listing it. `trusted_origins` counts only in a trusted project.

Velune judges a request by its method and address. It cannot know what the server really does.

## All settings

```toml
[resources.http]
enabled = true                  # false hides this integration
trusted_origins = []            # exact addresses, such as "http://localhost:5000"
allow_private_network = false   # true trusts every private address
allow_loopback = true           # false refuses this computer, unless listed
default_environment = "development"
redact_response_fields = []     # more field names to mask in answers
connect_timeout = 5.0           # seconds
read_timeout = 30.0
write_timeout = 30.0
timeout = 30.0                  # for the whole request
max_response_bytes = 2097152    # 2 MiB
max_request_bytes = 1048576     # 1 MiB
max_redirects = 5
max_connections = 10
collections_dir = ".velune/api/collections"
max_collection_requests = 100

[resources.http.environments.development]
base_url = "http://localhost:5000"
variables = { api_version = "v1" }
secret_variables = { demo_password = "demo-password" }
auth = "dev-token"
production = false
extra_origins = []              # more addresses that may receive its secrets
verify_tls = true               # false only for your own test certificate
headers = { Accept = "application/json" }
```

## Related

[/resource](../slash-commands/resource.md) · [Permissions and safety](../safety-and-data/permissions.md)
