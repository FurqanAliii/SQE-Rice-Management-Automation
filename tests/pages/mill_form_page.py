from selenium.webdriver.common.by import By

from .base_page import BasePage


class MillFormPage(BasePage):
    NAME = (By.NAME, "mill_name")
    MOBILE = (By.NAME, "mobile")
    SUBMIT = (By.CSS_SELECTOR, "form.card button[type='submit']")

    def load(self):
        return self.open("/add_mill/")

    def save(self, name, mobile):
        self.visible(self.NAME).send_keys(name)
        self.visible(self.MOBILE).send_keys(mobile)
        self.visible(self.SUBMIT).click()
