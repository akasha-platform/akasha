import base64
import io
import json
import unittest
import urllib.request

from akasha_agent import aws, github, web


def part(segment):
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


class AppJwt(unittest.TestCase):
    def test_claims_and_signature(self):
        seen = []

        def sign(data):
            seen.append(data)
            return b"\x01\x02\xff"

        token = github.app_jwt(6134469, sign, now=1_800_000_000)
        header, claims, signature = token.split(".")
        self.assertEqual(part(header), {"alg": "RS256", "typ": "JWT"})
        self.assertEqual(part(claims), {"iat": 1_799_999_940, "exp": 1_800_000_540, "iss": "6134469"})
        self.assertEqual(seen, [f"{header}.{claims}".encode()])
        self.assertEqual(signature, "AQL_")  # base64url, no padding


class S3Ranges(unittest.TestCase):
    def test_region_and_service(self):
        document = {"prefixes": [
            {"ip_prefix": "52.95.154.0/23", "region": "eu-west-3", "service": "S3"},
            {"ip_prefix": "52.95.156.0/24", "region": "eu-west-3", "service": "AMAZON"},
            {"ip_prefix": "3.5.0.0/19", "region": "eu-west-1", "service": "S3"},
            {"ip_prefix": "52.95.154.0/23", "region": "eu-west-3", "service": "S3"}]}
        self.assertEqual(aws.s3_ranges("eu-west-3", document), ["52.95.154.0/23"])

    def test_none_is_an_error(self):
        with self.assertRaises(aws.AwsError):
            aws.s3_ranges("eu-west-3", {"prefixes": []})


class Web(unittest.TestCase):
    def follow(self, url):
        req = urllib.request.Request("https://api.github.com/repos/o/r/tarball/x",
                                     headers={"Authorization": "Bearer secret"})
        return web.Redirects().redirect_request(req, None, 302, "Found", {}, url)

    def test_authorization_stays_on_its_host(self):
        self.assertEqual(self.follow("https://api.github.com/other").get_header("Authorization"), "Bearer secret")
        self.assertIsNone(self.follow("https://codeload.github.com/o/r/tar.gz/x").get_header("Authorization"))
        self.assertIsNone(self.follow("http://api.github.com/other"))  # never to plain HTTP

    def test_answer_size(self):
        self.assertEqual(web._read(io.BytesIO(b"1234"), 4, "GET", "https://x/?token=t"), b"1234")
        with self.assertRaises(web.NetworkError) as raised:
            web._read(io.BytesIO(b"12345"), 4, "GET", "https://x/?token=t")
        self.assertNotIn("token", str(raised.exception))


class GitHubRefusal(unittest.TestCase):
    def test_reason_in_the_error(self):
        response = web.Response(403, {"content-type": "application/json; charset=utf-8",
                                      "x-accepted-github-permissions": "issues=write; pull_requests=write"},
                                json.dumps({"message": "Resource not accessible by integration"}).encode())
        self.assertEqual(github.why(response), " (Resource not accessible by integration; "
                                               "accepted permissions: issues=write; pull_requests=write)")

    def test_no_reason(self):
        self.assertEqual(github.why(web.Response(502, {}, b"<html>bad gateway</html>")), "")
        self.assertEqual(github.why(web.Response(404, {}, b"")), "")

    def test_comments_on_pull_requests(self):
        self.assertEqual(github.PERMISSIONS["pull_requests"], "write")
        self.assertEqual(github.PERMISSIONS["contents"], "read")  # never able to push or merge


if __name__ == "__main__":
    unittest.main()
