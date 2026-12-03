from selenium.webdriver.common.by import By

from .base_page import BasePage


class CustomerFormPage(BasePage):
    NAME = (By.NAME, "customer_name")
    MOBILE = (By.NAME, "mobile")
    SUBMIT = (By.CSS_SELECTOR, "form.card button[type='submit']")

    def load(self):
        return self.open("/customers/add/")

    def save(self, name, mobile=""):
        self.visible(self.NAME).send_keys(name)
        if mobile:
            self.visible(self.MOBILE).send_keys(mobile)
        self.visible(self.SUBMIT).click()
