# envcontract

Check that the environment variables your application needs are present before it starts. envcontract reports variable names and never prints their values. It uses only Python's standard library at runtime.

## Quick start

Create a contract called `env.required`:

```text
# One name per line
DATABASE_URL # database connection setting
API_KEY
```

Run it from this checkout with Python 3.9 or newer:

```sh
python envcontract.py env.required
```

Or install the package from a checkout with `python -m pip install .`, then run `envcontract env.required`.

You can also check an existing `.env.example` file, including lines prefixed with `export`. Bare variable names may include inline comments introduced by a space or tab followed by `#`. Values and comments in the file are ignored. Contracts are read line by line, so repeated large values do not require holding the entire file in memory. LF, CRLF, and CR separate declarations; other Unicode separators in values are not treated as new lines. Multiline and concatenated quoted dotenv values are not supported. A quoted value must end on the same line and may be followed by whitespace or a comment; other trailing content is rejected with exit code 2 before continuation lines are processed. Pass `-` as the contract to read from standard input. Both sources must be valid UTF-8 (an initial UTF-8 BOM is accepted); invalid encoding exits with code 2 without displaying offending bytes. The tool checks the **current process environment** and does not load `.env` files. Empty values are considered missing unless `--allow-empty` is supplied. Use `--json` for CI integration. To allow a listed setting to be absent or empty, pass `--optional NAME` (repeat the option for multiple names). Unknown names are rejected to catch typos.

For example, run `envcontract .env.example --json` in a deployment job to fail early when a required setting is missing.

Exit codes are 0 when all variables are present, 1 when any are missing or empty, and 2 when the contract cannot be read or contains an invalid name. Reports include variable names, so avoid putting secrets in names or contract file paths.

Run tests with `python -m unittest discover -s tests`.

## Why envcontract?

Use it when your deployment already supplies environment variables and you want a small check before starting your application. It does not load files into the environment, run shell code, or send values over the network.

## License

MIT. See [LICENSE](LICENSE).
