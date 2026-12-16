
# Noisy
[![CircleCI](https://circleci.com/gh/gremlintomsk/noisy/tree/master.svg?style=shield)](https://circleci.com/gh/gremlintomsk/noisy/tree/master)

A simple python script that generates random HTTP/DNS traffic noise in the background while you go about your regular web browsing, to make your web traffic data less valuable for selling and for extra obscurity.

Use a supported Python 3 interpreter (tested with Python 3.14).

## Getting Started

Clone the fork and install the pinned dependencies into a virtual environment.

```sh
git clone https://github.com/gremlintomsk/noisy.git
cd noisy
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python noisy.py --config config.json
```

Run `python noisy.py --help` for all options. Use `-c FILE` to select the config, `-t SECONDS` to limit the run, and `-l LEVEL` to set the log level.

Only the config file is required. Requests are paced using `min_sleep` and `max_sleep`, including redirects and failed connections. Only HTML responses up to 2 MiB after decompression are parsed.

To restrict crawling to specific sites, add an `allowed_hosts` array to the config. For example, `["example.org", "www.example.org"]` permits HTTPS on the default port for those exact names. The check applies to starting URLs, links and redirects. Without this option, links can leave the starting sites.

For repeated anonymous HTML requests, Noisy remembers validators for up to 128 URL and request-header combinations. A server can reply with HTTP 304 when a page is unchanged. Noisy keeps up to eight links from each cached page for navigation and discards the HTML body. It skips caching for private responses, cookie-bearing requests and unsupported `Vary` headers.

After HTTP 429 with a valid `Retry-After`, Noisy pauses visits to that hostname, including redirect targets. Other sites continue at the configured pace. If all starting sites are paused, Noisy waits until one becomes available or the run times out. This state lasts for the current process.

Set `"load_static_assets": true` to fetch up to one linked stylesheet and one image per successful HTML document. This option is off by default. Asset requests share a 64 KiB response-body budget per document, in addition to the 2 MiB HTML limit. They use the document’s origin, skip asset redirects and follow the same host restrictions, request spacing and cooldowns as page requests. The byte limit counts encoded response-body bytes read by the application. JavaScript and nested CSS resources are not loaded.

The default log records the hostname and HTTP status for each response, as well as redirect destinations and request failures.

## Build Using Docker

1. Build the image

`docker build -t noisy .`

**Or** if you'd like to build it for a **Raspberry Pi** with a supported ARM architecture:

`docker build -f Dockerfile.pi -t noisy .`

2. Create the container and run:

`docker run -it noisy --config config.json`

## Some examples

Run the [50-site .ru example](examples/ru-top50.json) with `python noisy.py -c examples/ru-top50.json`. See the [examples guide](examples/README.md) for the site list source and Docker instructions.

## Authors

* **Itay Hury** - *Initial work* - [1tayH](https://github.com/1tayH)

See also the list of [contributors](https://github.com/1tayH/Noisy/contributors) who participated in this project.

## License

This project is licensed under the GNU GPLv3 License - see the [LICENSE.md](LICENSE.md) file for details

## Acknowledgments

This project has been inspired by
* [RandomNoise](http://www.randomnoise.us)
* [web-traffic-generator](https://github.com/ecapuano/web-traffic-generator)
