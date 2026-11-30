const fieldLabels: Record<string, string> = {
  transaction_id: "Transaction ID",
  merchant_id: "Merchant",
  customer_id: "Customer ID",
  card_id: "Card ID",
  device_id: "Device ID",
  country: "Customer country",
  merchant_country: "Merchant country",
  mcc: "Merchant category code",
  is_disputed: "Disputed",
  amount: "Amount",
  timestamp: "Transaction time",
  currency: "Currency",
  Time: "Elapsed seconds",
  merchant_velocity: "Merchant transaction frequency",
  merchant_amount_z_score: "Amount deviation from merchant history",
  model_probability: "Fraud probability",
};

function knownLabel(field: string): string | undefined {
  return Object.prototype.hasOwnProperty.call(fieldLabels, field) ? fieldLabels[field] : undefined;
}

export function displayText(value: string): string {
  return value.replace(/\b[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+\b/g, (token) => knownLabel(token) ?? token.replace(/_/g, " "));
}

export function fieldLabel(field: string): string {
  const label = knownLabel(field) ?? displayText(field);
  return label.charAt(0).toUpperCase() + label.slice(1);
}
