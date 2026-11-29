"""IP real del cliente detras de proxies de confianza (CloudFront -> ALB -> front -> backend)."""
from starlette.requests import Request

from src.core.security.client_ip import client_ip, ip_from_address_header, is_trusted, parse_networks

LOCAL = parse_networks(["127.0.0.1", "::1"])
AWS = parse_networks(["127.0.0.1", "::1", "10.0.0.0/16", "172.16.0.0/12"])


def make_request(peer: str | None, headers: dict[str, str] | None = None) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": (peer, 12345) if peer else None,
    }
    return Request(scope)


class TestParseNetworks:
    def test_acepta_ips_y_cidr_e_ignora_invalidos(self):
        nets = parse_networks(["127.0.0.1", "10.0.0.0/16", "basura", "", "::1"])
        assert [str(n) for n in nets] == ["127.0.0.1/32", "10.0.0.0/16", "::1/128"]

    def test_is_trusted_con_rango(self):
        assert is_trusted("10.0.5.7", AWS)
        assert is_trusted("172.18.0.3", AWS)
        assert not is_trusted("203.0.113.9", AWS)
        assert not is_trusted(None, AWS)


class TestAddressHeader:
    def test_formatos(self):
        assert ip_from_address_header("198.51.100.10:46532") == "198.51.100.10"
        assert ip_from_address_header("198.51.100.10") == "198.51.100.10"
        assert ip_from_address_header("2001:db8::1:46532") == "2001:db8::1"
        assert ip_from_address_header("[2001:db8::1]:443") == "2001:db8::1"
        assert ip_from_address_header("no-es-ip:80") is None
        assert ip_from_address_header("") is None
        assert ip_from_address_header(None) is None


class TestCompatibilidadLocal:
    """Comportamiento de siempre: front en 127.0.0.1 reenvia una sola IP."""

    def test_peer_no_confiable_ignora_encabezados(self):
        req = make_request("203.0.113.9", {"x-forwarded-for": "1.2.3.4", "cloudfront-viewer-address": "5.6.7.8:1"})
        assert client_ip(req, LOCAL, header="cloudfront-viewer-address") == "203.0.113.9"

    def test_front_local_reenvia_ip_del_navegador(self):
        req = make_request("127.0.0.1", {"x-forwarded-for": "198.51.100.10"})
        assert client_ip(req, LOCAL, header="") == "198.51.100.10"

    def test_sin_encabezado_devuelve_el_peer(self):
        assert client_ip(make_request("127.0.0.1"), LOCAL, header="") == "127.0.0.1"

    def test_ipv4_mapeada(self):
        assert client_ip(make_request("::ffff:127.0.0.1", {"x-forwarded-for": "198.51.100.10"}), LOCAL, header="") == "198.51.100.10"

    def test_xff_invalido_devuelve_el_peer(self):
        assert client_ip(make_request("127.0.0.1", {"x-forwarded-for": "no-ip"}), LOCAL, header="") == "127.0.0.1"


class TestDetrasDeAws:
    def test_front_en_docker_reenvia_ip_real(self):
        # El front (172.18.0.5) reenvia la IP que obtuvo de CloudFront-Viewer-Address.
        req = make_request("172.18.0.5", {"x-forwarded-for": "198.51.100.10"})
        assert client_ip(req, AWS, header="cloudfront-viewer-address") == "198.51.100.10"

    def test_directo_por_alb_usa_cloudfront_viewer_address(self):
        req = make_request("10.0.1.20", {
            "x-forwarded-for": "198.51.100.10, 130.176.1.1",
            "cloudfront-viewer-address": "198.51.100.10:50000",
        })
        assert client_ip(req, AWS, header="cloudfront-viewer-address") == "198.51.100.10"

    def test_xff_de_derecha_a_izquierda_salta_proxies_de_confianza(self):
        req = make_request("10.0.1.20", {"x-forwarded-for": "198.51.100.10, 172.18.0.5, 10.0.1.30"})
        assert client_ip(req, AWS, header="") == "198.51.100.10"

    def test_ip_falsa_a_la_izquierda_no_engana(self):
        # El atacante manda X-Forwarded-For: 1.1.1.1; el proxy agrega su IP real a la derecha.
        req = make_request("10.0.1.20", {"x-forwarded-for": "1.1.1.1, 198.51.100.10"})
        assert client_ip(req, AWS, header="") == "198.51.100.10"

    def test_encabezado_de_cliente_falso_se_ignora_si_el_peer_no_es_de_confianza(self):
        req = make_request("198.51.100.66", {"cloudfront-viewer-address": "1.1.1.1:1"})
        assert client_ip(req, AWS, header="cloudfront-viewer-address") == "198.51.100.66"

    def test_encabezado_invalido_cae_a_xff(self):
        req = make_request("10.0.1.20", {"cloudfront-viewer-address": "basura", "x-forwarded-for": "198.51.100.10"})
        assert client_ip(req, AWS, header="cloudfront-viewer-address") == "198.51.100.10"

    def test_todo_de_confianza_devuelve_el_mas_lejano(self):
        req = make_request("10.0.1.20", {"x-forwarded-for": "172.18.0.9, 10.0.1.30"})
        assert client_ip(req, AWS, header="") == "172.18.0.9"
