from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC

from .base_page import BasePage


class ProductFormPage(BasePage):
    RICE_NAME = (By.NAME, "rice_name")
    HSN_CODE = (By.NAME, "hsn_code")
    GST_PERCENT = (By.NAME, "gst_percent")
    ACTIVE = (By.NAME, "is_active")
    SUBMIT = (By.CSS_SELECTOR, "form.form button[type='submit']")

    def add(self):
        return self.open("/products/add/")

    def edit(self, product_id):
        return self.open(f"/products/edit/{product_id}/")

    def save(self, rice_name, hsn_code, gst_percent, active=True):
        self.visible(self.RICE_NAME).clear()
        self.visible(self.RICE_NAME).send_keys(rice_name)
        self.visible(self.HSN_CODE).clear()
        self.visible(self.HSN_CODE).send_keys(hsn_code)
        self.visible(self.GST_PERCENT).clear()
        self.visible(self.GST_PERCENT).send_keys(str(gst_percent))
        checkbox = self.visible(self.ACTIVE)
        if checkbox.is_selected() != active:
            checkbox.click()
        current_url = self.driver.current_url
        self.visible(self.SUBMIT).click()
        self.wait.until(EC.url_changes(current_url))
