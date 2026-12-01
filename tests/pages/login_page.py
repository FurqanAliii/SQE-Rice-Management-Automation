from selenium.webdriver.common.by import By

from .base_page import BasePage


class LoginPage(BasePage):
    PATH = "/account/login/"
    USERNAME = (By.ID, "id_username")
    PASSWORD = (By.ID, "id_password")
    SUBMIT = (By.CSS_SELECTOR, "form.auth-form button[type='submit']")
    HEADING = (By.CSS_SELECTOR, ".auth-head h1")
    ALERT = (By.CSS_SELECTOR, ".auth-msg[role='alert']")

    def load(self):
        return self.open(self.PATH)

    def login(self, username, password):
        self.visible(self.USERNAME).send_keys(username)
        self.visible(self.PASSWORD).send_keys(password)
        self.visible(self.SUBMIT).click()

    @property
    def heading(self):
        return self.visible(self.HEADING).text

    @property
    def alert(self):
        return self.visible(self.ALERT).text
