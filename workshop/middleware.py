from ipaddress import IPv4Address, IPv4Network

from django.conf import settings

PRIVATE_IPV4_NETWORKS = (
    IPv4Network("10.0.0.0/8"),
    IPv4Network("172.16.0.0/12"),
    IPv4Network("192.168.0.0/16"),
)


def _is_private_ipv4_host(host):
    address, separator, port = host.partition(":")
    if separator and (
        not port.isascii() or not port.isdecimal() or len(port) > 5 or not 1 <= int(port) <= 65535
    ):
        return False

    try:
        ip = IPv4Address(address)
    except ValueError:
        return False
    return any(ip in network for network in PRIVATE_IPV4_NETWORKS)


class ALBHealthCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.AWS_ALB_HEALTH_CHECK:
            if (
                request.method == "GET"
                and request.path_info == "/health/"
                and request.headers.get("User-Agent") == "ELB-HealthChecker/2.0"
                and _is_private_ipv4_host(request.headers.get("Host", ""))
            ):
                from workshop.views import health

                return health(request)

            request.get_host()

        return self.get_response(request)
