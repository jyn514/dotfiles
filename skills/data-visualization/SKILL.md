---
name: data-visualization
description: Design, create, or review charts, plots, and other visual displays of quantitative data. Use when choosing what to plot, turning exploratory results into a figure for an audience, diagnosing a hard-to-read data chart, or checking whether a figure supports a claim. Use ui-design for rendering and interaction, holistic-writing for the surrounding explanation, and the relevant analysis discipline for deciding how to measure or model the data. Not for diagrams without quantitative data or routine export and styling changes that leave interpretation unchanged.
---

# Data visualization

## Start with the reader's comparison

An exploratory figure helps someone ask several questions of the same data. An explanatory figure gives someone a way to check a particular finding. Find out which job the figure has at its destination. A plot in a blog post and a plot in its linked evidence bundle can legitimately look different.

Name the comparison the reader needs to make. Find the values that answer it, and look for a case that could limit the finding: another period, subgroup, threshold, or reasonable measurement choice. Match the check to the claim: “every year” requires checking every year in scope. Use the same evidence to choose the chart and the strength of the claim. If the proposed takeaway is stronger than the data, narrow the takeaway or show the counterexample rather than removing the context that makes the claim false.

When reviewing a chart without its source data, assess the design and what the visible evidence supports. Say which values or claims you cannot verify; lack of source rows need not block a critique of the figure.

## Choose what readers compare directly

- If the question is how a measure changes over calendar time, fix the measurement horizon and plot that measure against calendar time. If the question is how it changes as records age, plot elapsed age. Keep both dimensions visible when their interaction is the finding, not merely because the data has both.
- If readers need to compare two groups at the same time and age, try a plot of their difference before asking them to match cells across two panels. Label the direction and mark zero; keep absolute levels available if the size of the underlying rates matters. If readers need to compare all the groups, use a shared scale and emphasize the intended comparison rather than dropping the others.
- If readers need to see regions or threshold crossings in a heatmap, try a few distinct color bands before a subtle gradient. If they need to see a small difference within a band, give them exact values or a display that resolves the difference. Use the same color mapping in panels meant to be compared. Distinguish missing or uncertain values with marks other than the color for low values.

## Check what a mark actually means

When source data is available, trace a representative mark back to its source rows. Identify the population and denominator, what starts and ends the measurement, and how the chart handles missing follow-up. For a rolling window, specify which date the column marks, how wide the window is, and how far it advances. A trailing year advanced one month at a time shares 11 months of filings with its neighbor; a run of darker columns is not a run of independent observations. A recent filing that has not reached the target age is not evidence that it resolved quickly. Where you can compute bounds, show them as bounds rather than plotting an unknown as zero or joining a lower bound into an apparently exact trend.

Make the first view intelligible without a methods lesson. Give an explanatory figure a title whose takeaway survives reading the chart; give an exploratory figure a title that identifies the question it helps answer. Name the metric in words the reader can parse at a glance. Put a qualification beside the affected mark if it changes the reading; put detailed inclusion rules in a caption or linked methods. Use [holistic-writing](../holistic-writing/SKILL.md) when the surrounding explanation needs to guide readers from an example to a conclusion.

## Worked choice: proposal waits

Eight panels can show how the fraction still waiting falls with age for eight filing years. They let a reader find a crossover: one project has more proposals still waiting at one year but fewer at three years. If the post's question is instead whether *one-year waits* grew, keep one year fixed and plot the percentage still waiting by filing year. Emphasize the featured project, keep the relevant peer lines in view, and show incomplete recent years as ranges. Keep the eight panels available for the reader who wants to examine the crossover. The simpler plot makes a narrower claim; neither figure shows who could have moved a proposal forward.

## Verify what the reader receives

When you have the source data, check representative plotted values, including an incomplete case if there is one. When creating or modifying a figure, open the export at its intended display size; when reviewing, use the rendered artifact available to you. Try the comparison from the title without using implementation knowledge: can you find the series, read the quantity, and tell where the evidence is incomplete? Verify that the caption, accessible description, and any linked data agree with the plot. Use [ui-design](../ui-design/SKILL.md#verify-the-rendered-result) for browser layout or interactive charts. Match effects to the request: a critique or prototype does not replace the live chart.
