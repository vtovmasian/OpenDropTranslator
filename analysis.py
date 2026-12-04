import pandas as pd

pd.set_option("display.max_columns", None)
pd.set_option("display.width", None)


df = pd.read_csv("all_experiments_metrics.csv")

metric_columns = [
	"Steps",
	"Mixing Ops",
	"Storage Ops",
	"Concurrent Storage Use",
	"Reactant Usage",
	"Reactant Waste",
	"Total Waste Droplets",
]

for column in metric_columns:
	df[column] = pd.to_numeric(df[column], errors="coerce")

df["Reactant Waste Ratio"] = df["Reactant Waste"].div(
	df["Reactant Usage"].replace(0, pd.NA)
)

overall_means = df[metric_columns + ["Reactant Waste Ratio"]].mean(numeric_only=True)

aggregate_df = (
	df.groupby("Experiment", as_index=False)
	.agg(
		mean_steps=("Steps", "mean"),
		mean_mixing_ops=("Mixing Ops", "mean"),
		mean_storage_ops=("Storage Ops", "mean"),
		mean_concurrent_storage_use=("Concurrent Storage Use", "mean"),
		mean_reactant_usage=("Reactant Usage", "mean"),
		mean_reactant_waste_ratio=("Reactant Waste Ratio", "mean"),
		mean_total_waste_droplets=("Total Waste Droplets", "mean"),
	)
)

print("Overall means:")
print(overall_means)
print()
print("Input columns:")
print(df.columns.tolist())
print()
print("Means by experiment:")
print(aggregate_df)