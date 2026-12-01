from selenium.webdriver.common.by import By

from .base_page import BasePage


class DashboardPage(BasePage):
    HEADING = (By.CSS_SELECTOR, ".page-head h1")

    @property
    def heading(self):
        return self.visible(self.HEADING).text
