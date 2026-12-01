# Copyright 2025 openGemini Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
request header builders shared by the http based clients
"""

import base64

from opengemini_client.models import AuthType, Config
from opengemini_client.url_const import UrlConst


def build_request_headers(config: Config, method: str, url_path: str, headers: dict = None,
                          body_present: bool = False) -> dict:
    """
    build the headers of one http request

    :param config: client config
    :param method: http method, such as GET/POST
    :param url_path: url path, such as /query
    :param headers: user provided headers, they are copied and never mutated
    :param body_present: whether the request carries a body, Content-Encoding is only set when it does
    :return: the headers to be sent
    """
    result = dict(headers) if headers else {}

    if config.gzip_enabled:
        result.setdefault("Accept-Encoding", "gzip")
        if body_present:
            result.setdefault("Content-Encoding", "gzip")

    auth_config = config.auth_config
    if auth_config is None:
        return result

    if method in UrlConst.no_auth_required.get(url_path, ()):
        return result

    if auth_config.auth_type == AuthType.PASSWORD:
        encode_string = f"{auth_config.username}:{auth_config.password}"
        result["Authorization"] = "Basic " + base64.b64encode(encode_string.encode()).decode()
    elif auth_config.auth_type == AuthType.TOKEN:
        # NOTE: confirm the scheme with the deployed cluster, some builds expect "Bearer" instead of "Token"
        result["Authorization"] = f"Token {auth_config.token}"

    return result
