# SPDX-License-Identifier: Apache-2.0
"""Every message a user can get. The compiler stops at the first one and writes nothing."""


class V3Error(Exception):
    def __init__(self, code, text, line=None):
        self.code, self.text, self.line = code, text, line
        super().__init__(f"{code}  {'line %d: ' % line if line else ''}{text}")
