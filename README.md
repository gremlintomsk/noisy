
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

The program can accept a number of command line arguments:
```
$ python noisy.py --help
usage: noisy.py [-h] [--log -l] --config -c [--timeout -t]

optional arguments:
  -h, --help    show this help message and exit
  --log -l      logging level
  --config -c   config file
  --timeout -t  for how long the crawler should be running, in seconds
```
Only the config file is required. Requests are paced using `min_sleep` and `max_sleep`, including redirects and failed connections. Only HTML responses up to 2 MiB after decompression are parsed.

To restrict crawling to specific sites, add an `allowed_hosts` array to the config. For example, `["example.org", "www.example.org"]` permits HTTPS on the default port for those exact names. The check applies to starting URLs, links and redirects. Without this option, links can leave the starting sites.

The default log records the hostname and HTTP status for each response, as well as redirect destinations and request failures.

## Build Using Docker

1. Build the image

`docker build -t noisy .`

**Or** if you'd like to build it for a **Raspberry Pi** with a supported ARM architecture:

`docker build -f Dockerfile.pi -t noisy .`

2. Create the container and run:

`docker run -it noisy --config config.json`

## Some examples

Some edge-cases examples are available on the `examples` folder. You can read more there [examples/README.md](examples/README.md).

## Authors

* **Itay Hury** - *Initial work* - [1tayH](https://github.com/1tayH)

See also the list of [contributors](https://github.com/1tayH/Noisy/contributors) who participated in this project.

## License

This project is licensed under the GNU GPLv3 License - see the [LICENSE.md](LICENSE.md) file for details

## Acknowledgments

This project has been inspired by
* [RandomNoise](http://www.randomnoise.us)
* [web-traffic-generator](https://github.com/ecapuano/web-traffic-generator)
