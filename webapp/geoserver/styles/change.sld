<?xml version="1.0" encoding="UTF-8"?>
<!-- Change 2020 to 2024: from*10+to for confident change (1 built, 2 crop, 3 veg, 4 bare, 5 water), 255 uncertain, 0 none. -->
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>change</Name>
    <UserStyle>
      <Title>Change 2020 to 2024 (raster)</Title>
      <FeatureTypeStyle>
        <Rule>
          <RasterSymbolizer>
            <ColorMap type="values">
              <ColorMapEntry color="#000000" quantity="0" opacity="0" label="No change"/>
              <ColorMapEntry color="#e31a1c" quantity="21" label="Cropland to built-up"/>
              <ColorMapEntry color="#fd8d3c" quantity="31" label="Other to built-up"/>
              <ColorMapEntry color="#fd8d3c" quantity="41"/>
              <ColorMapEntry color="#fd8d3c" quantity="51"/>
              <ColorMapEntry color="#969696" quantity="12" label="Any other change"/>
              <ColorMapEntry color="#969696" quantity="13"/>
              <ColorMapEntry color="#969696" quantity="14"/>
              <ColorMapEntry color="#969696" quantity="15"/>
              <ColorMapEntry color="#969696" quantity="23"/>
              <ColorMapEntry color="#969696" quantity="24"/>
              <ColorMapEntry color="#969696" quantity="25"/>
              <ColorMapEntry color="#969696" quantity="32"/>
              <ColorMapEntry color="#969696" quantity="34"/>
              <ColorMapEntry color="#969696" quantity="35"/>
              <ColorMapEntry color="#969696" quantity="42"/>
              <ColorMapEntry color="#969696" quantity="43"/>
              <ColorMapEntry color="#969696" quantity="45"/>
              <ColorMapEntry color="#969696" quantity="52"/>
              <ColorMapEntry color="#969696" quantity="53"/>
              <ColorMapEntry color="#969696" quantity="54"/>
              <ColorMapEntry color="#d9d9d9" quantity="255" opacity="0.5" label="Uncertain change"/>
            </ColorMap>
          </RasterSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>
