"""Install unittest isolation as soon as the tests package is imported."""

from tests._isolation import install_unittest_isolation

install_unittest_isolation()
