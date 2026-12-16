# Examples

## Visit 50 popular .ru sites

The [example config](ru-top50.json) uses the first 50 .ru domains in the December 10, 2026 snapshot of the [NetAPI ranking for Russia](https://netapi.com/top-websites/ru/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). It sends the desktop Yandex Browser 25.12 User-Agent for Linux and waits 60–180 seconds between requests. Each visit can follow one navigation link. The profile also enables same-origin CSS and images, with up to two asset requests and 64 KiB of asset data per HTML document. HTTPS links and redirects are limited to the listed domains and their exact `www` hosts.

From the repository root, run either command:

```sh
python noisy.py -c examples/ru-top50.json
docker run --rm -v "$PWD/examples/ru-top50.json:/config.json:ro" noisy
```

## Run multiple containers using `docker-compose`

`docker-compose` is useful if you want to run more than one container at the same time, to generate more noise. To do so, simply run the following commands:
```
$ cd examples/docker-compose
$ docker-compose build
$ docker-compose up --scale noisy=<number-of-containers>
```

## Set noisy to run automatically via systemd

You can use systemd to start noisy.py automatically on every boot. The provided
example service assumes that you have the script copied to /opt/noisy and that
the files are readable by the service’s dynamic user. Create the virtual environment in /opt/noisy/.venv and install requirements.txt there as described in the main README. You can change these
values to suit your needs.

To configure the service:
```
$ sudo cp examples/systemd/noisy.service /etc/systemd/system
$ sudo systemctl daemon-reload
$ sudo systemctl enable noisy && sudo systemctl start noisy
```

You can view the script's output by running:
```
$ journalctl -f -u noisy
```
