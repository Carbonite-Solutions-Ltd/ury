# Copyright (c) 2023, Tridz Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class URYProductionUnit(Document):
	def validate(self):
		self._dedupe("users", "user")
		self._dedupe("menu_courses", "menu_course")

	def _dedupe(self, table, field):
		"""Drop blank and repeated rows, which only clutter the table."""
		rows = self.get(table) or []
		seen = set()
		kept = []
		for row in rows:
			value = row.get(field)
			if not value or value in seen:
				continue
			seen.add(value)
			kept.append(row)
		if len(kept) != len(rows):
			self.set(table, kept)
