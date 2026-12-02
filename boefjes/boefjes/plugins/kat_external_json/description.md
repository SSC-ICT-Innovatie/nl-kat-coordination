This is an external assets database boefje that adds various objects as defined in the config by json path queries. As there is no real input for this boefje, it runs on the network object (usually "internet").

To make the API call work, there are four configs variables:

- `DB_URL`; the URL where the API for the database lives (without path, with port), for example `http://host.docker.internal:9000`.
- `DB_ACCESS_TOKEN`; an API access token as `GET` parameter.
- `DB_ORGANIZATION_IDENTIFIER`; by default uses the organisation ID in KAT. If this is not preferred it can be changed to something else. Otherwise, make sure that the organization code in kat matches the id of the organisation in the database.
- `DB_ENDPOINT_FORMAT`; a Python format string with all variables above (optionally empty) and any path specifics of the API. E.g. `{DB_URL}/api/v1/participants/assets/{DB_ORGANIZATION_IDENTIFIER}?access_token={DB_ACCESS_TOKEN}' (without quotes)`

The response expected is JSON, and using the configured `json path queries` various object types can be selected.

For example, if your api returns:

```json
{
  "ip_addresses": [
    { "address": "198.51.100.2" },
    { "address": "2001:db8:ffff:ffff:ffff:ffff:ffff:ffff" },
    { "address": "192.0.2.0/24" }
  ],
  "domains": [{ "name": "example.com" }]
}
```

Two logical configured json path queries make sense:
type: ipaddress
pathquery: $.ip_addresses[*].address

type: hostname
pathquery: $.domains[*].name

Clearance level for fetched items is set to whatever you configured as the scan level for that type.
N.B. `BOEFJES_SCAN_PROFILE_WHITELIST='{"kat_external_json_normalize": X}'` needs to be set, where X is the maximum allowed scan level, this is an env var. otherwise it is set to `L0`.
