from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC

from .base_page import BasePage


class ProductListPage(BasePage):
    PATH = "/products/"
    SEARCH_INPUT = (By.CSS_SELECTOR, "form.search-box input[name='q']")
    SEARCH_BUTTON = (By.CSS_SELECTOR, "form.search-box button[type='submit']")
    PRODUCT_NAMES = (By.CSS_SELECTOR, "table tbody tr td:nth-child(2) b")

    def load(self):
        return self.open(self.PATH)

    def search(self, query):
        search_input = self.visible(self.SEARCH_INPUT)
        search_input.clear()
        search_input.send_keys(query)
        self.visible(self.SEARCH_BUTTON).click()
        self.wait.until(EC.staleness_of(search_input))
        self.visible((By.CSS_SELECTOR, "table tbody"))

    @property
    def product_names(self):
        self.visible((By.CSS_SELECTOR, "table tbody"))
        return [element.text for element in self.driver.find_elements(*self.PRODUCT_NAMES)]
